"""One owner per document across processes, and an order both stores keep.

The ninth outside re-check proved three faults that share one cause: a
repair, or a replayed record, decided on reads taken earlier and acted with
no lock another process shared -- the lock was this process's alone -- and a
publication's random token said which publication it was, not what came
first. Now:

- **One owner across processes.** Every decision that changes either store
  about a document -- a publication and its record, an undo, an unindex and
  its mark, every repair of the index reconcile, a delete -- is made inside
  the document's hold (``DocumentRepository.holding_document_index``:
  SQLite's write lock on the Documents store, Postgres's advisory lock of
  the document), from reads taken inside it.
- **An order.** Each publication and unindex takes the next place in the
  document's order, kept by both stores (``documents.index_sequence``,
  ``document_chunks.index_sequence``, ``knowledge_chunks.index_sequence``
  and ``withdrawn_sequence``); a reconcile of mixed-age stores decides by it
  (``ingestion._index_repair``).
- **The current publication.** A record is written only while the library
  holds every chunk under the very publication it names, read in the
  record's own transaction.
- **A library gone is said so** (``library_not_found``), also when it went
  before the vectors were written.

Each of the re-check's reproductions is here on both Documents backends,
with a control that shows the old behaviour fails: the hold made into no
lock at all (``_no_owner``), the decision by a token alone, or the version
alone. The holds' blocking is proved on the database itself: Postgres names
the waiter in ``pg_locks``; SQLite refuses its write lock to anyone else.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents import knowledge as documents_knowledge
from kazma_core.documents.models import DocumentId
from kazma_core.documents.repository import PublicationNotHeld
from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id

from tests import test_knowledge_sessions_interleave as h
from tests._as_request import in_space, tests_own
from tests._knowledge_backends import document_locks, documents_backend

#: How long a step waits for another thread to reach a point it must reach.
_WAIT = 20.0


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def backend(request, monkeypatch):
    yield from documents_backend(request.param, monkeypatch, "owner")


@pytest.fixture
def world(backend, tmp_path, monkeypatch):
    """The two-session world (``test_knowledge_sessions_interleave``),
    settled first: every store agrees, C put back. The document every case
    is about is B (``world.b1``, its current version, recorded)."""
    h._wire(monkeypatch)
    w = h._world(tmp_path, backend)
    assert not h._settled(w)
    _trace_locks(w, monkeypatch)
    w.target = w.b1
    w.doc = str(w.target.document_id)
    w.scope = {"tenant_id": w.tenant, "library_id": "docs", "document_id": w.target.document_id}
    with in_space(w.tenant, h.OWNER):
        yield w


# ── reading both stores ──────────────────────────────────────────────────


def _recorded(s, w) -> set[tuple[str, int]]:
    """``(publication, order)`` of the target's record in "docs"."""
    return {(row.publication, row.index_sequence) for row in s.repository.list_document_chunks(**w.scope)}


def _held(s, w) -> set[str]:
    """The publications the library holds the target searchable under."""
    return {row["publication"] for row in s.store.get_document_chunks(**{**w.scope, "document_id": w.doc})}


def _hits(s, w) -> int:
    return len(s.index.search_document_sync("Drainage", **{**w.scope, "document_id": w.doc}))


def _reconcile(s, w) -> dict:
    report = s.documents.reconcile_index(tenant_id=w.tenant)
    assert not report["failed"], report["failed"]
    return report


def _work(report: dict) -> dict:
    return {key: len(report[key]) for key in ("reindexed", "taken_out", "mismatched", "conflict", "withdrawn")
            if report[key]}


def _unindex(s, w) -> str:
    result = s.adapter.unindex_document(**w.scope, actor_id=h.OWNER)
    return "unindexed" if result.ok else str(result.code)


def _rechunk(s) -> None:
    s.adapter._policy.initial = replace(s.adapter.config, indexing_chunk_tokens=6, indexing_overlap_tokens=1)


def _backup(conn: sqlite3.Connection, path) -> None:
    with closing(sqlite3.connect(path)) as dest:
        conn.backup(dest)


# ── the Documents rows of the target, as a restore of an older copy has them ─


def _documents_sql(w, sql: str, params: tuple = ()) -> list[dict]:
    """One statement on the Documents store, on its own connection (either
    backend); its rows as dicts."""
    if w.backend == "sqlite":
        with closing(sqlite3.connect(w.documents, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
    from kazma_core.db.postgres_pool import get_postgres_pool

    with tests_own(), get_postgres_pool().connection() as conn:
        cur = conn.execute(sql.replace("?", "%s"), params)
        rows = [dict(row) for row in cur.fetchall()] if cur.description else []
        conn.commit()
    return rows


def _documents_then(w) -> tuple[list[dict], int]:
    """The target's Documents rows and its document's order counter, now."""
    rows = _documents_sql(w, "SELECT * FROM document_chunks WHERE tenant_id = ? AND document_id = ?",
                          (w.tenant, w.doc))
    [counter] = _documents_sql(w, "SELECT index_sequence FROM documents WHERE tenant_id = ? AND id = ?",
                               (w.tenant, w.doc))
    return rows, int(counter["index_sequence"])


def _documents_restored(w, then: tuple[list[dict], int]) -> None:
    """The Documents store's rows of the target as they were *then*: what a
    restore of an older copy brings back for it."""
    rows, counter = then
    _documents_sql(w, "DELETE FROM document_chunks WHERE tenant_id = ? AND document_id = ?", (w.tenant, w.doc))
    for row in rows:
        names = list(row)
        _documents_sql(w, f"INSERT INTO document_chunks ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                       tuple(row[name] for name in names))
    _documents_sql(w, "UPDATE documents SET index_sequence = ? WHERE tenant_id = ? AND id = ?",
                   (counter, w.tenant, w.doc))


# ── controls: the decisions as they were ─────────────────────────────────


def _no_owner(monkeypatch) -> None:
    """The hold with no lock in it: what each process had before -- its own
    lock only (``test_knowledge_sessions_interleave.no_owner``)."""
    h.no_owner(monkeypatch)


def _repair_by_token(monkeypatch) -> None:
    """The reconcile's decision at ef45a4d9c: a token, no order. Tombstones
    of the publication the record names finish the unindex; tombstones of
    any other publication read as an older library restored -- the version
    is published again."""
    real = ingestion._index_repair

    def decide(library, recorded, held):
        rows = list(recorded)
        if held.searchable:
            return real(library, rows, held)
        named = ingestion._named(rows)
        if not held.tombstones:
            return "republish"
        if not named:
            return "conflict"
        return "finish_unindex" if any(p == named for _v, p in held.tombstones) else "republish"

    monkeypatch.setattr(ingestion, "_index_repair", decide)


def _repair_by_version(monkeypatch) -> None:
    """The reconcile's decision at de8be1213: any tombstone of the version."""
    real = ingestion._index_repair

    def decide(library, recorded, held):
        rows = list(recorded)
        versions = {str(row.version_id) for row in rows}
        if not held.searchable and any(v in versions for v, _p in held.tombstones):
            return "finish_unindex"
        return real(library, rows, held)

    monkeypatch.setattr(ingestion, "_index_repair", decide)


# ── High · an older Documents store beside a newer removal (and the other order) ─


@pytest.mark.parametrize("rule", ["by_order", "control_by_token"])
def test_an_older_documents_store_never_undoes_a_newer_removal(world, monkeypatch, rule):
    """The re-check's ``test_newer_removal``, two publications: the Documents
    store copied while P was indexed; P taken out, the same version indexed
    again as Q, Q taken out; the copy restored. The library holds Q's
    tombstones, whose order is past P's: the removal stands. The control
    (the token alone) read Q's tombstones as another publication's and put
    the removed text back."""
    s = h._Session(w := world, "before")
    try:
        [(p, p_order)] = _recorded(s, w)
        then = _documents_then(w)
        assert _unindex(s, w) == "unindexed"
        assert h._publish(s, w, w.target) == "indexed"
        [(q, q_order)] = _recorded(s, w)
        assert q != p and q_order > p_order and _held(s, w) == {q}
        assert _unindex(s, w) == "unindexed" and not _hits(s, w)
    finally:
        s.close()
    _documents_restored(w, then)
    if rule == "control_by_token":
        _repair_by_token(monkeypatch)
    r = h._Session(w, "restored")
    try:
        assert _recorded(r, w) == {(p, p_order)} and not _held(r, w) and not _hits(r, w)
        report, again = _reconcile(r, w), _reconcile(r, w)
        if rule == "control_by_token":
            assert _work(report) == {"reindexed": 1} and _hits(r, w) == 1, "the control: the removed text is back"
            return
        assert _work(report) == {"taken_out": 1} and _work(again) == {}
        assert not _recorded(r, w) and not _held(r, w) and not _hits(r, w)
    finally:
        r.close()


def test_an_older_documents_store_beside_a_newer_publication_records_it(world):
    """The same restore with Q still searchable: the library holds the
    version under a newer publication than the record names -- equal chunk
    ids, which read as agreement before the reconcile compared
    publications. The record is made to name what the library holds."""
    s = h._Session(w := world, "before")
    try:
        [(p, _order)] = _recorded(s, w)
        then = _documents_then(w)
        assert _unindex(s, w) == "unindexed"
        assert h._publish(s, w, w.target) == "indexed"
        [(q, q_order)] = _recorded(s, w)
    finally:
        s.close()
    _documents_restored(w, then)
    r = h._Session(w, "restored")
    try:
        assert {named for named, _o in _recorded(r, w)} == {p} and _held(r, w) == {q}
        assert any(problem.startswith("B: recorded under publication")
                   for problem in h._disagreements(w, c_may_be_missing=False)), "the harness sees the other token"
        report = _reconcile(r, w)
        assert _work(report) == {"reindexed": 1, "mismatched": 1} and _work(_reconcile(r, w)) == {}
        assert _recorded(r, w) == {(q, q_order)} and _held(r, w) == {q} and _hits(r, w) == 1
        assert not h._disagreements(w, c_may_be_missing=False)
    finally:
        r.close()


@pytest.mark.parametrize("rule", ["by_order", "control_extra_only"])
def test_an_older_knowledge_store_never_brings_back_a_newer_removal(world, monkeypatch, rule):
    """The other order, two publications: the Knowledge store copied while
    P was searchable; P taken out, Q indexed and taken out; the copy
    restored. The Documents store's own rows carry Q's removal, past P's
    order: the restored text goes again. The control (a document the store
    does not record, reported and kept until ``prune``) kept it searchable."""
    s = h._Session(w := world, "before")
    try:
        older = w.run / "older-knowledge.db"
        _backup(s.store._get_conn(), older)
        assert _unindex(s, w) == "unindexed"
        assert h._publish(s, w, w.target) == "indexed"
        assert _unindex(s, w) == "unindexed"
    finally:
        s.close()
    w.knowledge = older
    if rule == "control_extra_only":
        monkeypatch.setattr(ingestion, "_withdrawn_later", lambda *_a: False)
    r = h._Session(w, "restored")
    try:
        assert not _recorded(r, w) and _hits(r, w) == 1
        report = r.documents.reconcile_index(tenant_id=w.tenant)
        assert not report["failed"]
        if rule == "control_extra_only":
            assert len(report["extra"]) == 1 and _hits(r, w) == 1, "the control: the removed text stays"
            return
        assert len(report["withdrawn"]) == 1 and not _hits(r, w) and not _held(r, w)
        assert _work(_reconcile(r, w)) == {} and not r.documents.reconcile_index(tenant_id=w.tenant)["extra"]
    finally:
        r.close()


@pytest.mark.parametrize("rule", ["by_order", "control_by_version"])
def test_an_older_knowledge_store_never_cancels_a_newer_publication(world, monkeypatch, rule):
    """And its twin: the Knowledge store copied after P was taken out; Q
    indexed; the copy restored beside the record of Q. Q's order is past
    the library's latest unindex: Q is published again. The control (any
    tombstone of the version) finished the unindex and lost Q."""
    s = h._Session(w := world, "before")
    try:
        assert _unindex(s, w) == "unindexed"
        older = w.run / "older-knowledge.db"
        _backup(s.store._get_conn(), older)
        assert h._publish(s, w, w.target) == "indexed"
        assert _unindex(s, w) == "unindexed" and h._publish(s, w, w.target) == "indexed"
    finally:
        s.close()
    w.knowledge = older
    if rule == "control_by_version":
        _repair_by_version(monkeypatch)
    r = h._Session(w, "restored")
    try:
        assert _recorded(r, w) and not _hits(r, w)
        report = _reconcile(r, w)
        if rule == "control_by_version":
            assert _work(report) == {"taken_out": 1} and not _recorded(r, w), "the control: Q is lost"
            return
        assert _work(report) == {"reindexed": 1} and _work(_reconcile(r, w)) == {} and _hits(r, w) == 1
        assert not h._disagreements(w, c_may_be_missing=False)
    finally:
        r.close()


# ── the hold, proved on the database ─────────────────────────────────────


def _trace_locks(w, monkeypatch):
    if w.backend != "postgres":
        return
    w.pids = {}
    lock = h.repository_pg._lock_document_index

    def traced(cur, tenant, document):
        # Read from the very connection about to request the advisory lock.
        w.pids[threading.current_thread(), tenant, str(document)] = cur.connection.info.backend_pid
        lock(cur, tenant, document)

    monkeypatch.setattr(h.repository_pg, "_lock_document_index", traced)


def _blocked(rows, owner, waiter):
    return (owner != waiter
            and any(r["pid"] == owner and r["granted"] for r in rows)
            and any(r["pid"] == waiter and not r["granted"] and owner in r["blockers"] for r in rows))


def _waiting_on_the_hold(w, peer: Any, owner_thread=None) -> str:
    """Wait until another session waits for the document's hold the owner
    has, and say how that was seen on the database: Postgres's ``pg_locks``
    names a waiting advisory lock beside the granted one of the same key;
    SQLite's write lock is held, so no other connection can take it."""
    deadline = time.monotonic() + _WAIT
    if w.backend == "sqlite":
        while time.monotonic() < deadline:
            if not h._write_lock_free(w.documents) and peer.trying.is_set():
                return "sqlite write lock held"
            time.sleep(0.01)
        raise AssertionError("no session waited for the hold")
    from kazma_core.db.postgres_pool import get_postgres_pool

    owner_thread = owner_thread or threading.current_thread()

    def poll():
        # A third connection in its own context, also under Spaces.
        with tests_own(), get_postgres_pool().connection() as conn:
            while time.monotonic() < deadline:
                owner = w.pids.get((owner_thread, w.tenant, peer.target))
                waiter = w.pids.get((peer.thread, w.tenant, peer.target))
                if owner and waiter:
                    assert conn.info.backend_pid not in (owner, waiter)
                    rows = document_locks(conn, w.tenant, [peer.target])
                    conn.commit()
                    if _blocked(rows, owner, waiter):
                        return f"pg_locks: {waiter} blocked by {owner}"
                time.sleep(0.01)
        raise AssertionError("no worker waited for this document's advisory lock")

    with ThreadPoolExecutor(max_workers=1) as observer:
        return observer.submit(poll).result(timeout=_WAIT + 5)


class _Peer:
    """Session B's step on a thread of its own, with when it asked for the
    hold of *w*'s document and when it got it -- its own thread's holds
    only; on SQLite every document's hold is the store's one write lock, so
    its first hold of any document."""

    def __init__(self, session: Any, w: Any, step: Any, document: str | None = None) -> None:
        self.session, self.trying, self.result = session, threading.Event(), None
        self.asked_at = self.got_at = None
        real = session.repository.holding_document_index
        target = self.target = document or w.doc
        any_document = w.backend == "sqlite"

        @contextmanager
        def watched(**kw):
            mine = threading.current_thread() is self.thread and (any_document or str(kw["document_id"]) == target)
            if mine:
                self.asked_at = self.asked_at or time.monotonic()
                self.trying.set()
            with real(**kw):
                if mine:
                    self.got_at = self.got_at or time.monotonic()
                yield

        session.repository.holding_document_index = watched

        def run() -> None:
            h._CURRENT.session = session
            with in_space(w.tenant, h.OWNER):
                try:
                    self.result = step()
                except BaseException as exc:  # noqa: BLE001 - said to the test
                    self.result = exc

        self.thread = threading.Thread(target=run, name="session-B", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def join(self) -> Any:
        self.thread.join(timeout=_WAIT * 3)
        assert not self.thread.is_alive(), "session B never finished"
        return self.result


def _released_at(session: Any) -> list[float]:
    """When *session*'s outermost holds began releasing (wraps its repository)."""
    ended: list[float] = []
    real = session.repository.holding_document_index
    depth = [0]

    @contextmanager
    def watched(**kw):
        depth[0] += 1
        try:
            with real(**kw):
                yield
                # Start of release. Postgres can wake B before A's COMMIT
                # reply reaches Python. The database proves the handoff.
                if depth[0] == 1:
                    ended.append(time.monotonic())
        finally:
            depth[0] -= 1

    session.repository.holding_document_index = watched
    return ended


def _remake(b, w) -> str:
    """Delete the library and make it again, empty (another generation)."""
    h._CURRENT.session = b
    assert h._delete(b, w) == "deleted"
    token = set_current_tenant_id(w.tenant)
    try:
        b.store.create_library("docs", "Made again")
    finally:
        reset_current_tenant_id(token)
    return "remade"


def test_a_hold_waits_for_the_holder_on_the_database(backend, tmp_path, monkeypatch):
    """Two sessions -- what two processes have: their own connections --
    ask for the same document's hold. The second waits until the first
    ends, seen on the database (``pg_locks`` / SQLite's write lock), and
    gets it only after (by the clock of both). A hold of another document on
    Postgres does not wait (the lock is the document's); SQLite's is the
    store's write lock, which every document's hold waits for."""
    h._wire(monkeypatch)
    w = h._world(tmp_path, backend)
    _trace_locks(w, monkeypatch)
    acquired, finish = threading.Event(), threading.Event()
    a, b = h._Session(w, "A"), h._Session(w, "B")
    try:
        with in_space(w.tenant, h.OWNER):
            doc = DocumentId(w.documents_ids["B"])
            def take() -> str:
                with b.repository.holding_document_index(tenant_id=w.tenant, document_id=doc):
                    acquired.set()
                    assert finish.wait(_WAIT)
                    return "held"

            peer = _Peer(b, w, take, document=str(doc))
            with a.repository.holding_document_index(tenant_id=w.tenant, document_id=doc):
                peer.start()
                seen = _waiting_on_the_hold(w, peer)
                assert peer.got_at is None, f"B got the hold while A held it ({seen})"
                if w.backend == "postgres":
                    other = DocumentId(w.documents_ids["D"])
                    started = time.monotonic()
                    with a.repository.holding_document_index(tenant_id=w.tenant, document_id=other):
                        assert time.monotonic() - started < 2.0, "another document's hold waited"
                released = time.monotonic()
            assert acquired.wait(_WAIT) and peer.got_at >= released, seen
            if w.backend == "postgres":
                from kazma_core.db.postgres_pool import get_postgres_pool

                with tests_own(), get_postgres_pool().connection() as conn:
                    [lock] = document_locks(conn, w.tenant, [doc])
                    assert lock["pid"] == w.pids[peer.thread, w.tenant, str(doc)] and lock["granted"]
            finish.set()
            assert peer.join() == "held"
            h._no_transaction_left(w, a, b)
    finally:
        finish.set()
        a.close()
        b.close()


# ── High · a repair never acts on reads a peer changed ───────────────────


@pytest.mark.parametrize("owner", ["held", "control_no_owner"])
@pytest.mark.parametrize("peer_step", ["unindex", "remake"])
def test_a_repair_of_other_chunks_never_undoes_a_peers_removal(world, monkeypatch, owner, peer_step):
    """The re-check's ``test_repair_race``: an older Knowledge copy beside a
    record of the same version under smaller chunks. Session A's reconcile
    reads both inside the document's hold and decides to publish again;
    there B takes the document out (or deletes the library and makes it
    again). B waits for A's hold (seen on the database), then removes: the
    text is gone and the replacement library empty. The control (no lock
    across processes) let B remove during A's pause, and A put the text back
    -- into the replacement library too."""
    if owner == "control_no_owner":
        _no_owner(monkeypatch)
    s = h._Session(w := world, "before")
    try:
        older = w.run / "older-knowledge.db"
        _backup(s.store._get_conn(), older)
        _rechunk(s)
        assert h._publish(s, w, w.target) == "indexed"
        assert len(s.repository.list_document_chunks(**w.scope)) > 1
    finally:
        s.close()
    w.knowledge = older
    a, b = h._Session(w, "repair"), h._Session(w, "peer")
    try:
        assert len(a.store.get_document_chunks(**{**w.scope, "document_id": w.doc})) == 1
        step = (lambda: _unindex(b, w)) if peer_step == "unindex" else (lambda: _remake(b, w))
        peer = _Peer(b, w, step)
        released = _released_at(a)
        read = a.store.document_state
        seen: list[str] = []

        def paused(**kw):
            state = read(**kw)
            if kw["document_id"] == w.doc and not seen:
                peer.start()
                if owner == "held":
                    seen.append(_waiting_on_the_hold(w, peer))
                else:
                    seen.append(f"peer ran: {peer.join()}")
            return state

        a.store.document_state = paused
        report = a.documents.reconcile_index(tenant_id=w.tenant)
        result = peer.join()
        assert seen, "the repair never read the document"
        if owner == "control_no_owner":
            assert result in ("unindexed", "remade") and _hits(a, w) == 1, "the control: the removed text is back"
            return
        assert result in ("unindexed", "remade") and peer.got_at >= released[0], (seen, peer.got_at, released)
        assert len(report["mismatched"]) == 1, report
        assert not _hits(a, w) and not _recorded(a, w) and not _held(a, w)
        assert not h._settled(w)
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize("owner", ["held", "control_no_owner"])
def test_a_repair_during_a_peers_publication_never_undoes_its_removal(world, monkeypatch, owner):
    """The re-check's ``test_no_restore`` (no restore, no injected failure):
    B publishes smaller chunks and stops before their record; A's reconcile
    sees the mismatch. B records them and takes the document out. A waits
    for B's hold, then reads what holds -- nothing to repair. The control (no
    lock across processes) read during B's pause and published the text
    again after B removed it."""
    if owner == "control_no_owner":
        _no_owner(monkeypatch)
    w = world
    a, b = h._Session(w, "startup"), h._Session(w, "peer")
    try:
        _rechunk(b)
        stopped, go = threading.Event(), threading.Event()
        record = b.repository.record_indexed_version

        def held_back(**kw):
            stopped.set()
            assert go.wait(_WAIT)
            return record(**kw)

        b.repository.record_indexed_version = held_back

        def publish_then_remove() -> str:
            assert h._publish(b, w, w.target) == "indexed"
            return _unindex(b, w)

        peer = _Peer(b, w, publish_then_remove)
        peer.start()
        assert stopped.wait(_WAIT)
        read = a.store.document_state

        def after_reading(**kw):
            state = read(**kw)
            if kw["document_id"] == w.doc and not go.is_set():
                go.set()
                assert peer.join() == "unindexed"  # the peer finished meanwhile: only without the hold
            return state

        a.store.document_state = after_reading
        repair = _Peer(a, w, lambda: a.documents.reconcile_index(tenant_id=w.tenant))
        repair.start()
        if owner == "held":
            seen = _waiting_on_the_hold(w, repair, peer.thread)
            assert repair.got_at is None, seen
            go.set()
        report = repair.join()
        assert not isinstance(report, BaseException), report
        assert peer.join() == "unindexed"
        if owner == "control_no_owner":
            assert len(report["reindexed"]) == 1 and _hits(a, w) == 1, "the control: the removed text is back"
            return
        assert not report["reindexed"] and not report["failed"], report
        assert not _hits(a, w) and not _recorded(a, w) and not h._settled(w)
    finally:
        a.close()
        b.close()


# ── Medium · a replay held back past a newer publication ─────────────────


@pytest.mark.parametrize("owner", ["held", "snapshot_only", "control_no_owner"])
def test_a_late_replay_never_records_a_replaced_publication(world, monkeypatch, owner):
    """The re-check's ``test_late_replay``: A replays the recorded version P
    and stops before its record; B takes the document out and indexes it
    again as Q. With the hold, B waits: A records P, then B's removal and
    Q follow, and the record names Q. With no lock across processes
    (``snapshot_only``), the record's own snapshot refuses P: the library
    holds the chunks under Q. The control (neither) recorded P over Q --
    a disagreement the harness now names. Then a failed mark: the reconcile
    finishes the removal, never publishing the text again."""
    if owner != "held":
        _no_owner(monkeypatch)
    if owner == "control_no_owner":
        real = documents_knowledge.DocumentKnowledgeAdapter._searchable_now
        monkeypatch.setattr(documents_knowledge.DocumentKnowledgeAdapter, "_searchable_now",
                            lambda self, library_id, ids, **kw: real(self, library_id, ids,
                                                                     generation=kw.get("generation")))
    w = world
    a, b = h._Session(w, "late"), h._Session(w, "fresh")
    try:
        [(p, _order)] = _recorded(a, w)
        record = a.repository.record_indexed_version
        go = threading.Event()

        def remove_and_publish() -> str:
            assert _unindex(b, w) == "unindexed"
            return h._publish(b, w, w.target)

        peer = _Peer(b, w, remove_and_publish)

        def held_back(**kw):
            assert kw["publication"] == p
            peer.start()
            if owner == "held":
                _waiting_on_the_hold(w, peer)
                assert peer.got_at is None
            else:
                assert peer.join() == "indexed"
            return record(**kw)

        a.repository.record_indexed_version = held_back
        answered = h._publish(a, w, w.target)
        assert peer.join() == "indexed"
        [(q, _q_order)] = {(row["publication"], 0) for row in a.store.get_document_chunks(**{**w.scope,
                                                                                              "document_id": w.doc})}
        if owner == "control_no_owner":
            assert answered == "indexed" and _recorded(a, w) == {(p, _order)} and q != p
            assert any("publication" in problem for problem in h._disagreements(w, c_may_be_missing=False)), \
                "the control: a record naming a replaced publication, said by the harness"
            return
        assert answered == ("indexed" if owner == "held" else "document_index_failed")
        assert {named for named, _o in _recorded(a, w)} == {q} != {p}
        assert not h._disagreements(w, c_may_be_missing=False)
        # A failed mark next: the removal is finished, never undone.
        conn = b.store._get_conn()
        denied: list[str] = []

        def refusal(action, table, *rest):
            if not denied and action == sqlite3.SQLITE_READ and table == "knowledge_chunks":
                denied.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        mark = b.repository.tombstone_document_chunks

        def refused_mark(**kw):
            conn.set_authorizer(refusal)
            try:
                return mark(**kw)
            finally:
                conn.set_authorizer(None)

        b.repository.tombstone_document_chunks = refused_mark
        with pytest.raises(sqlite3.DatabaseError):
            b.adapter.unindex_document(**w.scope, actor_id=h.OWNER)
        assert denied == ["knowledge_chunks"] and _recorded(b, w) and not _hits(b, w)
        assert _work(_reconcile(b, w)) == {"taken_out": 1} and not _recorded(b, w) and not _hits(b, w)
        assert not h._settled(w)
    finally:
        a.close()
        b.close()


def test_a_record_of_a_publication_the_library_no_longer_holds_is_refused(world):
    """The record's own snapshot: the chunk ids held, under another
    publication, refuse the record (nothing written)."""
    s = h._Session(w := world, "one")
    try:
        before = _recorded(s, w)
        rows = s.repository.list_document_chunks(**w.scope)
        chunks = [SimpleNamespace(chunk_id=row.id, document_id=row.document_id, version_id=row.version_id,
                                  source_sha256=row.source_sha256, source_url=row.source_url,
                                  chunk_index=row.chunk_index, chunk_hash=row.chunk_hash, page_start=row.page_start,
                                  page_end=row.page_end, block_ids=row.block_ids, block_hashes=row.block_hashes,
                                  coordinates=row.coordinates, metadata=row.metadata,
                                  parser=row.provenance.get("parser"),
                                  parser_version=row.provenance.get("parser_version")) for row in rows]
        generation = s.store.library_generation("docs")
        with pytest.raises(PublicationNotHeld), s.repository.holding_document_index(
                tenant_id=w.tenant, document_id=w.target.document_id):
            s.repository.record_indexed_version(
                **{**w.scope, "version_id": w.target.version_id}, chunks=chunks, publication="a-replaced-one",
                still_published=lambda ids: s.adapter._searchable_now("docs", ids, generation=generation,
                                                                      publication="a-replaced-one"))
        assert _recorded(s, w) == before
        # Its control: asked without the publication, the same chunks pass.
        assert s.adapter._searchable_now("docs", [row.id for row in rows], generation=generation) == {
            row.id for row in rows}
    finally:
        s.close()


# ── a library deleted before the vectors is said as gone ─────────────────


@pytest.mark.parametrize("rule", ["base_handled", "control_unhandled"])
def test_a_library_deleted_before_the_vectors_is_not_found(world, monkeypatch, rule):
    """The re-check's ``test_codes[writing_copies]``: the library deleted
    after the record, just before the vectors are written. The answer is
    ``library_not_found``, nothing recorded in a library that is gone. The
    control (the base ``KnowledgeLibraryGone`` unhandled) answered a failure
    to retry."""
    if rule == "control_unhandled":
        class _Unrelated(Exception):
            """Matches nothing raised."""

        monkeypatch.setattr(documents_knowledge, "KnowledgeLibraryGone", _Unrelated)
    a, b = h._Session(w := world, "publisher"), h._Session(w, "deleter")
    try:
        real = a.store.writing_copies

        def deleted_first(*args, **kw):
            h._CURRENT.session = b
            assert h._delete(b, w) == "deleted"
            return real(*args, **kw)

        a.store.writing_copies = deleted_first
        answered = h._publish(a, w)
        assert answered == ("library_not_found" if rule == "base_handled" else "document_index_failed")
        assert not h._disagreements(w, c_may_be_missing=False)
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize("history", ["add_remove", "remove_add", "control_rewind"])
def test_latest_add_survives_two_knowledge_restores(world, monkeypatch, history):
    """Restoring K1 and K2 in either order must preserve the exact add at D3."""
    rewind = history == "control_rewind"
    w = world
    one, two = w.run / "add.db", w.run / "remove.db"
    with closing(h._Session(w, "history")) as s:
        _backup(s.store._get_conn(), one)
        assert _unindex(s, w) == "unindexed"
        _backup(s.store._get_conn(), two)
        assert h._publish(s, w, w.target) == "indexed"
        [(latest, order)] = _recorded(s, w)
        assert order == 3

    for copy in ((two, one) if history == "remove_add" else (one, two)):
        w.knowledge = copy
        with closing(h._Session(w, "restore")) as s:
            if rewind:
                publish = s.store.publish_document_version

                def old_shortcut(_publish=publish, **kw):
                    kw.pop("minimum_sequence", None)
                    return _publish(**kw)

                monkeypatch.setattr(s.store, "publish_document_version", old_shortcut)
            report = _reconcile(s, w)
            assert not _work(_reconcile(s, w))
            if rewind and copy == two:
                assert _work(report) == {"taken_out": 1}
                assert not _recorded(s, w) and not _hits(s, w)
                continue
            [(token, sequence)] = _recorded(s, w)
            held = s.store.document_state(**w.scope)
            assert held.publications == {token} and held.sequences == {sequence}
            assert _hits(s, w) == 1
            if rewind:
                assert sequence == 1
            else:
                assert (token, sequence) == (latest, order)
                assert _documents_then(w)[1] == order


@pytest.mark.parametrize("last", ["documents", "knowledge"])
@pytest.mark.parametrize("twice", [False, True])
@pytest.mark.parametrize("renumber", [False, True])
def test_restore_last_removal(world, monkeypatch, last, twice, renumber):
    """A later removal at 4 still wins after repairing add 3 once or twice."""
    w = world
    k1, k2, k4 = (w.run / f"k{number}.db" for number in (1, 2, 4))
    with closing(h._Session(w, "history")) as s:
        _backup(s.store._get_conn(), k1)
        assert _unindex(s, w) == "unindexed"
        _backup(s.store._get_conn(), k2)
        assert h._publish(s, w, w.target) == "indexed"
        d3 = _documents_then(w)
        assert _unindex(s, w) == "unindexed"
        d4 = _documents_then(w)
        _backup(s.store._get_conn(), k4)
        assert (d3[1], d4[1]) == (3, 4)
        assert s.store.document_state(**w.scope).withdrawn == 4 and not _hits(s, w)

    _documents_restored(w, d3)
    for copy in ([k1, k2] if twice else [k1]):
        w.knowledge = copy
        with closing(h._Session(w, "repair")) as s:
            if renumber:
                # Round 11 used the explicit add path for every physical rewrite.
                publish = s.adapter.index_document_ir

                def as_add(*args, _publish=publish, **kw):
                    kw.pop("repair", None)
                    return _publish(*args, **kw)

                monkeypatch.setattr(s.adapter, "index_document_ir", as_add)
            assert _work(_reconcile(s, w))["reindexed"] == 1
            assert not _work(_reconcile(s, w)) and _hits(s, w) == 1

    if last == "documents":
        _documents_restored(w, d4)
    else:
        w.knowledge = k4
    with closing(h._Session(w, "last")) as s:
        first, second = _work(_reconcile(s, w)), _work(_reconcile(s, w))
        if renumber:
            if last == "knowledge" and not twice:
                assert first == second == {"conflict": 1} and _recorded(s, w)
            else:
                assert _hits(s, w) == 1
            return
        assert first == ({"withdrawn": 1} if last == "documents" else {"taken_out": 1})
        assert not second and not _hits(s, w) and not _held(s, w) and not _recorded(s, w)
        assert s.store.document_state(**w.scope).withdrawn == s.repository.withdrawn_index_sequence(**w.scope) == 4


@pytest.mark.parametrize("rechunk", [False, True])
def test_empty_library_repair_preserves_decision(world, rechunk):
    w = world
    _first_document(w)
    empty = w.run / "empty.db"
    with closing(h._Session(w, "history")) as s:
        _backup(s.store._get_conn(), empty)
        assert h._publish(s, w, w.target) == "indexed"
        [(original, order)] = _recorded(s, w)
    w.knowledge = empty
    with closing(h._Session(w, "restore")) as s:
        if rechunk:
            _rechunk(s)
        assert _work(_reconcile(s, w)) == {"reindexed": 1}
        [(token, sequence)] = _recorded(s, w)
        assert sequence == order == _documents_then(w)[1] == 1
        assert (token != original) == rechunk
        assert _held(s, w) == {token} and s.store.document_state(**w.scope).sequences == {order}
        assert not _work(_reconcile(s, w))
        assert _unindex(s, w) == "unindexed"
        assert s.store.document_state(**w.scope).withdrawn == 2


def test_newer_library_add_keeps_its_order_when_rechunked(world):
    """K holds a newer add than the restored record, with a different layout."""
    w = world
    with closing(h._Session(w, "history")) as s:
        before = _documents_then(w)
        assert _unindex(s, w) == "unindexed"
        _rechunk(s)
        assert h._publish(s, w, w.target) == "indexed"
        [(latest, order)] = _recorded(s, w)
        assert order == 3 and len(s.repository.list_document_chunks(**w.scope)) > 1
    _documents_restored(w, before)
    with closing(h._Session(w, "restore")) as s:
        assert _work(_reconcile(s, w)) == {"mismatched": 1, "reindexed": 1}
        [(token, sequence)] = _recorded(s, w)
        assert token != latest and sequence == order
        assert _held(s, w) == {token} and _hits(s, w) == 1
        assert _documents_then(w)[1] == before[1] and not _work(_reconcile(s, w))
        assert _unindex(s, w) == "unindexed"
        assert s.store.document_state(**w.scope).withdrawn == order + 1


@pytest.mark.parametrize("redate", [False, True])
def test_sweep_does_not_redate_removal(world, monkeypatch, redate):
    w = world
    one = w.run / "one.db"
    with closing(h._Session(w, "history")) as s:
        _backup(s.store._get_conn(), one)
        assert _unindex(s, w) == "unindexed"
        two = _documents_then(w)
        assert h._publish(s, w, w.target) == "indexed"
        three = _documents_then(w)
        assert (two[1], three[1]) == (2, 3)

    w.knowledge = one
    _documents_restored(w, two)
    with closing(h._Session(w, "finish")) as s:
        if redate:
            remove = s.index.unindex_document

            def new_decision(**kw):
                kw["sequence"] = s.repository.next_index_sequence(tenant_id=w.tenant, document_id=w.target.document_id)
                return remove(**kw)

            monkeypatch.setattr(s.index, "unindex_document", new_decision)
        assert _work(_reconcile(s, w)) == {"withdrawn": 1} and not _hits(s, w)
        assert s.repository.withdrawn_index_sequence(**w.scope) == 2
        assert s.store.document_state(**w.scope).withdrawn == (3 if redate else 2)
        assert _documents_then(w)[1] == (3 if redate else 2)

    _documents_restored(w, three)
    with closing(h._Session(w, "later")) as s:
        first, second = _work(_reconcile(s, w)), _work(_reconcile(s, w))
        if redate:
            assert first == second == {"conflict": 1} and not _hits(s, w)
        else:
            assert first == {"reindexed": 1} and not second and _hits(s, w) == 1


@pytest.mark.parametrize("local_only", [False, True])
def test_other_library_sets_the_document_floor(world, monkeypatch, local_only):
    w = world
    archive = {**w.scope, "library_id": "archive"}
    with closing(h._Session(w, "history")) as s:
        s.index._vector_stores["archive"] = h._NoVector()
        token = set_current_tenant_id(w.tenant)
        try:
            s.store.create_library("archive", "Archive")
        finally:
            reset_current_tenant_id(token)
        before = _documents_then(w)
        assert s.adapter.index_document_ir(w.target, library_id="archive", tenant_id=w.tenant, actor_id=h.OWNER).ok
    _documents_restored(w, before)
    with closing(h._Session(w, "restored")) as s:
        top = s.store.document_state(**archive).top
        assert top == 2 and len(_reconcile(s, w)["extra"]) == 1
        if local_only:
            read = s.store.document_state

            def local(**kw):
                state = read(**kw)
                return state._replace(top=max(state.sequences, default=0))

            monkeypatch.setattr(s.store, "document_state", local)
        assert _unindex(s, w) == "unindexed"
        assert s.store.document_state(**w.scope).withdrawn == (top if local_only else top + 1)
        assert s.store.document_state(**archive).sequences == {top}


def _refuse_commit(s, w, monkeypatch):
    """Fail the actual outer COMMIT, after a successful record savepoint."""
    refused = []
    record = s.repository.record_indexed_version

    def after_record(**kw):
        result = record(**kw)
        if w.backend == "postgres":
            _, cur = s.repository._held_cursor(w.tenant, w.target.document_id)
            cur.execute("CREATE TEMP TABLE refuse_commit (n int UNIQUE DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP")
            cur.execute("INSERT INTO refuse_commit VALUES (1), (1)")
            refused.append("deferred")
        else:
            def deny(action, name, *_):
                if not refused and action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT":
                    refused.append("commit")
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            s.repository._conn.set_authorizer(deny)
        return result

    monkeypatch.setattr(s.repository, "record_indexed_version", after_record)
    return refused


@pytest.mark.parametrize("mode", ["direct", "abort", "abort_report", "control_early", "ok"])
def test_repair_commit(world, monkeypatch, mode):
    from kazma_core.db.pg_helpers import store_errors

    w = world
    early = w.run / "earlier.db"
    with closing(h._Session(w, "history")) as s:
        _backup(s.store._get_conn(), early)
        _rechunk(s)
        assert h._publish(s, w, w.target) == "indexed"
        record = _recorded(s, w)
    w.knowledge = early
    with closing(h._Session(w, "repair")) as s, monkeypatch.context() as patch:
        _rechunk(s)
        wrote, vectors = [], []
        publish = s.index.publish_document_version

        def capture(**kw):
            result = publish(**kw)
            assert result["published"]
            wrote.append(result["publication"])
            return result

        patch.setattr(s.index, "publish_document_version", capture)
        patch.setattr(s.index, "write_published_vectors", lambda *args: vectors.append(args[-1]["publication"]))
        if mode == "control_early":
            patch.setattr(s.adapter, "_withdraw_again", lambda *a, **kw: None)
            patch.setattr(s.adapter, "when_free", lambda work: work())
        if mode != "ok":
            refused = _refuse_commit(s, w, patch)
        if mode == "direct":
            assert h._publish(s, w, w.target) == "document_index_failed"
        elif mode in {"abort", "control_early"}:
            with pytest.raises(store_errors()):
                s.documents.reconcile_index(tenant_id=w.tenant)
        else:
            patch.setattr(ingestion, "spaces_enforced", lambda: True)
            report = s.documents.reconcile_index(tenant_id=w.tenant)
            assert (len(report["reindexed"]), len(report["failed"])) == ((1, 0) if mode == "ok" else (0, 1))
        assert len(wrote) == 1
        if mode != "ok":
            assert len(refused) == 1 and _recorded(s, w) == record
        if mode in {"control_early", "ok"}:
            assert vectors == wrote and _held(s, w) == set(wrote) and _hits(s, w)
        else:
            assert not vectors and not _held(s, w) and not _hits(s, w)
        if w.backend == "sqlite":
            assert not s.repository._conn.in_transaction
            s.repository._conn.set_authorizer(None)
        patch.undo()
        _reconcile(s, w)
        assert _held(s, w) == {token for token, _ in _recorded(s, w)} and _hits(s, w)


def test_repository_rollback_keeps_removal_cleanup_only(world, monkeypatch):
    w = world
    with closing(h._Session(w, "outer")) as s:
        calls = []
        monkeypatch.setattr(s.index, "retire_vectors", lambda *a: calls.append("retire"))
        with pytest.raises(RuntimeError, match="cancel"), s.repository.holding_document_index(
            tenant_id=w.tenant, document_id=w.target.document_id
        ):
            s.adapter.when_free(lambda: calls.append("success"))
            assert _unindex(s, w) == "unindexed" and not calls
            raise RuntimeError("cancel")
        assert calls == ["retire"] and not _hits(s, w)
        assert _work(_reconcile(s, w)) == {"taken_out": 1}


def test_unrelated_locks():
    """Feed the real observer a pair on the wrong key, DB or workers."""
    from unittest.mock import MagicMock

    def pair(db=7, hi=33, lo=44, sub=1, mode="ExclusiveLock", holder=21, waiter=22, blockers=(21,)):
        common = dict(database=db, classid=hi, objid=lo, objsubid=sub, mode=mode)
        return [dict(common, pid=holder, granted=True, blockers=[]),
                dict(common, pid=waiter, granted=False, blockers=blockers)]

    def observed(rows):
        conn = MagicMock()
        conn.execute.return_value.fetchall.side_effect = [[dict(db=7, hi=33, lo=44)], rows]
        return _blocked(document_locks(conn, "tenant", ["doc"]), 21, 22)

    assert observed(pair())
    for decoy in (pair(db=8), pair(hi=34), pair(lo=45), pair(sub=2), pair(mode="ShareLock"),
                  pair(holder=23), pair(waiter=24), pair(blockers=(23,))):
        # Negative control: the old key-only intersection accepts every pair.
        assert len({(r["classid"], r["objid"], r["objsubid"]) for r in decoy}) == 1
        assert {r["granted"] for r in decoy} == {False, True}
        assert not observed(decoy)


def _first_document(w):
    w.target = w.d1
    w.doc = str(w.target.document_id)
    w.scope["document_id"] = w.target.document_id


def _delete_document(s, w, *, adapter=False):
    from kazma_core.documents.service import DocumentService

    service = DocumentService(config=w.config, repository=s.repository, knowledge_adapter=s.adapter if adapter else None)
    return service.delete_document(tenant_id=w.tenant, actor_id=h.OWNER, document_id=w.target.document_id,
                                   reason="test").code


@pytest.mark.parametrize("unlocked", [False, True])
def test_no_adapter_while_held(world, monkeypatch, unlocked):
    """A first record is still invisible when delete starts on another connection."""
    from contextlib import nullcontext

    w = world
    _first_document(w)
    with closing(h._Session(w, "add")) as a, closing(h._Session(w, "delete")) as b:
        listing = b.repository.list_indexed_libraries
        hold = b.repository.holding_document_index
        reached = threading.Event()
        seen = []

        def listed(**kw):
            libraries = tuple(listing(**kw))
            seen.append(libraries)
            reached.set()
            return libraries

        def requested(**kw):
            if unlocked:
                return nullcontext()
            reached.set()
            return hold(**kw)

        monkeypatch.setattr(b.repository, "list_indexed_libraries", listed)
        monkeypatch.setattr(b.repository, "holding_document_index", requested)
        peer = _Peer(b, w, lambda: _delete_document(b, w))
        record = a.repository.record_indexed_version

        def pause(**kw):
            result = record(**kw)
            peer.start()
            assert reached.wait(_WAIT)
            if not seen:
                _waiting_on_the_hold(w, peer)
                assert peer.got_at is None
            return result

        monkeypatch.setattr(a.repository, "record_indexed_version", pause)
        assert h._publish(a, w, w.target) == "indexed"
        removed = peer.join()
        assert len(a.index.search_document_sync("Feedwater", **w.scope)) == 1
        if unlocked:
            assert seen == [()] and removed == "document_deleted" and not _recorded(a, w)
        else:
            assert seen == [("docs",)] and removed == "document_unindex_failed" and _recorded(a, w)
            assert _delete_document(b, w, adapter=True) == "document_deleted"
            assert not _recorded(a, w) and not a.index.search_document_sync("Feedwater", **w.scope)


@pytest.mark.parametrize("mode", ["no_adapter", "delete", "index", "before", "control_stale"])
def test_sweep_classifies_inside_the_hold(world, monkeypatch, mode):
    w = world
    _first_document(w)
    with closing(h._Session(w, "prepare")) as first:
        before = _documents_then(w)
        assert h._publish(first, w, w.target) == "indexed"
    _documents_restored(w, before)
    with closing(h._Session(w, "sweep")) as a, closing(h._Session(w, "peer")) as b:
        assert not _recorded(a, w) and a.index.search_document_sync("Feedwater", **w.scope)
        peer = _Peer(b, w, lambda: h._publish(b, w, w.target) if mode == "index"
                     else _delete_document(b, w, adapter=mode == "delete"))
        hold = a.adapter.holding
        if mode == "control_stale":
            stale = a.repository.get_document(tenant_id=w.tenant, document_id=w.target.document_id, include_deleted=True)
            monkeypatch.setattr(a.repository, "get_document", lambda **kw: stale)

        def run_peer():
            peer.start()
            assert peer.join() == ("indexed" if mode == "index" else "document_deleted")

        def before_hold(tenant, document):
            if str(document) == w.doc:
                run_peer()
            return hold(tenant, document)

        if mode == "before":
            run_peer()
        else:
            monkeypatch.setattr(a.adapter, "holding", before_hold)
        report = a.documents.reconcile_index(tenant_id=w.tenant, prune=mode == "index")
        assert not report["failed"]
        hits = len(a.index.search_document_sync("Feedwater", **w.scope))
        if mode == "control_stale":
            assert hits == 1 and len(report["extra"]) == 1
            return
        assert hits == int(mode == "index")
        assert not report["extra"]
        if mode in {"before", "no_adapter"}:
            assert len(report["orphaned"]) == len(report["pruned"]) == 1
        else:
            assert not report["orphaned"] and not report["pruned"]
        assert not _reconcile(a, w)["pruned"]
