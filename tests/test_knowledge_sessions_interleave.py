"""Two sessions interleaved: every Knowledge step leaves both stores agreeing.

``tests/test_knowledge_transactions_end_whole.py`` fails each statement of a
step once, alone. The eighth outside re-check noted that it ran one session
on SQLite only: "multi-session coverage remains unverified". Here two
sessions -- each what another Kazma process would have: its own Knowledge
store connection, its own Documents repository (its own SQLite connection,
or its own Postgres connections from the pool) and its own publication locks
-- run two steps against the same stores, interleaved: session A stops
before each call it makes into its stores, session B runs its whole step
there (or until it waits on a lock A holds), and A goes on. Every stop of A
is one schedule, A then B entirely, B then A entirely included.

The steps: a publication, a document's first publication, a publication
whose record fails (its undo), an unindex, a library delete
(``knowledge_lifecycle.delete_library``) and the index reconcile
(``DocumentIngestionService.reconcile_index``), each against the other steps
that touch the same document, in both roles. The world: library "docs"
holding document A (version 1 recorded, version 2 current), document B
(recorded) and a web page; document C recorded by the Documents store and
missing from the library (what a restored copy, or a delete that stopped part
way, leaves: the reconcile puts it back, a delete finishes its record); and
document D, never indexed.

After each schedule, read on connections of their own:

- no session holds a transaction, both SQLite write locks are free, no
  Postgres advisory lock is held, no closure is left, both stores answer;
- every step either did its work or said why it did not (no other failure);
- the library holds searchable exactly the chunks the Documents store records
  for A and B (C as recorded, or not yet put back), and nothing is recorded
  in a library that is gone; the keyword index holds exactly the searchable
  chunks;
- after one reconcile everything agrees and a second has nothing to do, and
  a library made again under the id gets none of the old text.

Controls: the checks catch a delete that leaves C's record (as at
de8be1213) and an undo by version ids; the interleaving -- and only it --
catches the undo that put the cached version back (0f8fc9a4a) and the delete
that did not close the library (before 136ec6a81).

Both Documents backends; the Postgres one under the CI Postgres job (and with
Spaces' second lock armed).
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import shutil
import sqlite3
import threading
import time
import uuid
import zlib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.indexer import knowledge_chunk_id
from kazma_core.documents.ingestion import DocumentIngestionError, DocumentIngestionService
from kazma_core.documents.knowledge import DocumentKnowledgeAdapter
from kazma_core.documents.models import BlockType, DocumentBlock, DocumentId, DocumentPage
from kazma_core.documents.policy import DocumentPolicy
from kazma_core.documents.repository import DocumentRepository
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores import knowledge_index, knowledge_ingest, knowledge_lifecycle
from kazma_core.stores.knowledge import KnowledgeStore
from kazma_core.stores.knowledge_index import KnowledgeIndex
from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
from kazma_core.web_acquire import crawl_jobs

from tests._as_request import in_space, tests_own
from tests._knowledge_backends import documents_backend
from tests.test_document_knowledge_phase6 import _config, _ir, _NoVector

OWNER = "owner"
PAGE = "https://example.com/valves"
#: How long session A waits for B to make another call before it goes on:
#: B is then waiting on a lock A holds (B finishes after A).
_STILL = 0.4


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def backend(request, monkeypatch):
    yield from documents_backend(request.param, monkeypatch, "pair")


# ── the world, made fresh for every schedule ─────────────────────────────


def _repository(backend_name: str, path: Path) -> Any:
    if backend_name == "sqlite":
        return DocumentRepository(path, tenant_quota_bytes=10**9)
    from kazma_core.db.postgres_pool import get_postgres_pool
    from kazma_core.documents.repository_pg import PostgresDocumentRepository

    return PostgresDocumentRepository(get_postgres_pool(), tenant_quota_bytes=10**9)


def _version(repository, tenant: str, document, text: str):
    digest = hashlib.sha256(f"{tenant}:{document.id}:{text}".encode()).hexdigest()
    blob = repository.register_blob(tenant_id=tenant, sha256=digest, byte_size=len(text), storage_kind="originals")
    version = repository.create_version(
        tenant_id=tenant, document_id=document.id, actor_id=OWNER, source_blob_id=blob.id, source_sha256=digest,
        original_filename="runbook.pdf", mime_type="application/pdf")
    return _ir(document.id, version.id, digest, [DocumentPage(1, (DocumentBlock(f"b-{text[:12]}", BlockType.TEXT,
                                                                                    text),))])


def _world(tmp_path: Path, backend) -> SimpleNamespace:
    """Library "docs": A (v1 recorded, v2 current and not indexed), B
    (recorded), C (recorded, missing from the library), D (never indexed)
    and a web page."""
    run = tmp_path / f"run-{uuid.uuid4().hex[:8]}"
    run.mkdir()
    world = SimpleNamespace(run=run, backend=backend.name, tenant=f"{backend.tenant}-{uuid.uuid4().hex[:6]}",
                            knowledge=run / "knowledge.db", documents=run / "documents.db",
                            config=_config(run, indexing_chunk_tokens=24, indexing_overlap_tokens=4), manifests={})
    seed = _Session(world, "seed")
    try:
        with in_space(world.tenant, OWNER):
            token = set_current_tenant_id(world.tenant)
            try:
                seed.store.create_library("docs", "Documents")
                seed.store.publish_page("docs", PAGE, [{"content": "Valve torque table for the north loop",
                                                        "chunk_index": 0}])
            finally:
                reset_current_tenant_id(token)
            repo = seed.repository
            docs = {name: repo.create_document(tenant_id=world.tenant, owner_id=OWNER, title=f"Runbook {name}")
                    for name in ("A", "B", "C", "D")}
            world.v1 = _version(repo, world.tenant, docs["A"], "Boiler pressure checks happen every spring")
            world.b1 = _version(repo, world.tenant, docs["B"], "Drainage pump seals are replaced yearly")
            world.c1 = _version(repo, world.tenant, docs["C"], "Cooling tower fans are balanced every autumn")
            for ir in (world.v1, world.b1, world.c1):
                assert seed.adapter.index_document_ir(ir, tenant_id=world.tenant, actor_id=OWNER,
                                                      library_id="docs").ok
            world.v2 = _version(repo, world.tenant, docs["A"], "Turbine bearings are greased every month")
            world.d1 = _version(repo, world.tenant, docs["D"], "Feedwater heaters are drained every week")
        world.documents_ids = {name: str(doc.id) for name, doc in docs.items()}
        for ir in (world.v1, world.v2, world.b1, world.c1, world.d1):
            world.manifests[(str(ir.document_id), str(ir.version_id))] = ir
    finally:
        seed.close()
    # C as a restored older copy of the library has it: never there.
    conn = sqlite3.connect(world.knowledge, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        gone = conn.execute("SELECT rowid, id FROM knowledge_chunks WHERE document_id = ?",
                            (world.documents_ids["C"],)).fetchall()
        conn.executemany("DELETE FROM knowledge_chunks_fts WHERE rowid = ? AND chunk_id = ?", gone)
        conn.execute("DELETE FROM knowledge_chunks WHERE document_id = ?", (world.documents_ids["C"],))
        conn.execute("COMMIT")
    finally:
        conn.close()
    return world


class _Manifests:
    def __init__(self, manifests: dict) -> None:
        self._manifests = manifests

    def for_space(self, _tenant: str) -> _Manifests:
        return self

    def read_manifest(self, *, document_id: Any, version_id: Any) -> dict | None:
        ir = self._manifests.get((str(document_id), str(version_id)))
        return None if ir is None else {"ir": ir.to_dict()}


class _Audit:
    def record(self, **_kwargs: Any) -> None:
        """The audit trail is not what these schedules are about."""


class _Documents:
    """The Documents platform as a library delete and the index reconcile
    reach it (``DocumentIngestionService``'s own methods), over one
    session's repository and adapter."""

    reconcile_index = DocumentIngestionService.reconcile_index
    _put_back_in_the_index = DocumentIngestionService._put_back_in_the_index
    _settle_unrecorded = DocumentIngestionService._settle_unrecorded
    indexed_document_ids = DocumentIngestionService.indexed_document_ids

    def __init__(self, session: _Session, manifests: dict) -> None:
        self.repository = session.repository
        self.knowledge_adapter = session.adapter
        self._policy = session.adapter._policy
        self.storage = _Manifests(manifests)
        self.audit = _Audit()
        self._said_failures: set = set()

    def unindex_document(self, *, tenant_id: str, actor_id: str, document_id: Any, library_id: str,
                         library_generation: str | None = None) -> dict:
        result = self.knowledge_adapter.unindex_document(
            tenant_id=tenant_id, actor_id=actor_id, library_id=library_id, document_id=DocumentId(document_id),
            library_generation=library_generation)
        return DocumentIngestionService._result_payload(result)


class _Session:
    """What one Kazma process has: its own connections to both stores, its
    own adapter and its own publication locks (the in-process lock a second
    process does not share)."""

    def __init__(self, world: SimpleNamespace, name: str) -> None:
        self.name = name
        self.store = KnowledgeStore(str(world.knowledge))
        self.repository = _repository(world.backend, world.documents)
        self.index = KnowledgeIndex(store=self.store)
        self.index._vector_stores["docs"] = _NoVector()
        self.index.clear_vectors = lambda *_a: True
        self.adapter = DocumentKnowledgeAdapter(repository=self.repository, knowledge_store=self.store,
                                                knowledge_index=self.index, config=world.config,
                                                policy=DocumentPolicy(world.config))
        locks = tuple(threading.RLock() for _ in range(64))
        self.adapter.publication_lock = (
            lambda tenant, document: locks[zlib.crc32(f"{tenant}\x1f{document}".encode()) % len(locks)])
        self.documents = _Documents(self, world.manifests)

    def watch(self, hook: Callable[[str], None]) -> Callable[[], None]:
        """*hook* is called before every call this session makes into its
        two stores (their public methods, nested ones too) until the
        returned function is called."""
        watched: list[tuple[Any, str]] = []
        for target in (self.store, self.repository):
            for name in dir(type(target)):
                static = inspect.getattr_static(type(target), name, None)
                if name.startswith("_") or not inspect.isfunction(static) or name in vars(target):
                    continue
                bound = getattr(target, name)

                def called(*args: Any, _bound: Any = bound, _name: str = name, **kwargs: Any) -> Any:
                    hook(_name)
                    return _bound(*args, **kwargs)

                setattr(target, name, called)
                watched.append((target, name))

        def unwatch() -> None:
            for target, name in watched:
                vars(target).pop(name, None)

        return unwatch

    def close(self) -> None:
        self.store.close()
        self.repository.close()


# ── the steps ────────────────────────────────────────────────────────────

_CURRENT = threading.local()


def _wire(monkeypatch) -> None:
    """The lifecycle's delete reaches the session of the thread it runs on."""
    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: _CURRENT.session.store)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: _CURRENT.session.index)
    monkeypatch.setattr(ingestion, "get_ingestion_service", lambda: _CURRENT.session.documents)
    monkeypatch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
    monkeypatch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
    monkeypatch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)


def _publish(session, world, ir=None) -> str:
    result = session.adapter.index_document_ir(ir or world.v2, tenant_id=world.tenant, actor_id=OWNER,
                                               library_id="docs")
    return "indexed" if result.ok else str(result.code)


def _publish_new(session, world) -> str:
    """The first publication of a document the library never held."""
    return _publish(session, world, world.d1)


class _Refused(RuntimeError):
    """The record this schedule refuses."""


def _undo(session, world) -> str:
    """A publication whose record is refused once: its undo runs."""
    record = session.repository.record_indexed_version

    def refused(**kwargs: Any) -> Any:
        session.repository.record_indexed_version = record
        raise _Refused("the record was refused")

    session.repository.record_indexed_version = refused
    try:
        return _publish(session, world)
    finally:
        session.repository.record_indexed_version = record


def _unindex(session, world) -> str:
    result = session.adapter.unindex_document(tenant_id=world.tenant, actor_id=OWNER, library_id="docs",
                                              document_id=DocumentId(world.documents_ids["A"]))
    return "unindexed" if result.ok else str(result.code)


def _delete(session, world) -> str:
    try:
        outcome = knowledge_lifecycle.delete_library("docs")
    except knowledge_lifecycle.KnowledgeDocumentsUnavailable as exc:
        return f"refused: {exc}"
    assert outcome["complete"], outcome
    return "deleted" if outcome["deleted"] else "not_this_library"


def _reconcile(session, world) -> str:
    """The reconcile; a document it could not put back because the other
    step deleted the library or took the document out meanwhile is said
    (its code), anything else is the check's to catch."""
    report = session.documents.reconcile_index(tenant_id=world.tenant)
    codes = sorted({str(item.get("code")) for item in report["failed"]})
    return f"reconciled conflict={len(report['conflict'])} failed={','.join(codes)}"


STEPS: dict[str, Callable[[Any, Any], str]] = {
    "publish": _publish, "publish_new": _publish_new, "undo": _undo, "unindex": _unindex, "delete": _delete,
    "reconcile": _reconcile,
}

#: Every step against the steps that touch its document, in both roles.
PAIRS = [
    ("publish", "unindex"), ("unindex", "publish"),
    ("publish", "delete"), ("delete", "publish"),
    ("undo", "unindex"), ("unindex", "undo"),
    ("undo", "publish"), ("publish", "undo"),
    ("undo", "delete"),
    ("unindex", "delete"), ("delete", "unindex"),
    ("reconcile", "delete"), ("delete", "reconcile"),
    ("reconcile", "unindex"), ("reconcile", "publish"),
    ("delete", "publish_new"), ("publish_new", "delete"),
]

#: What a step may answer besides doing its work: the other step got there
#: first, and the step said so.
SAID = {
    "publish": {"indexed", "library_not_found", "document_index_failed"},
    "publish_new": {"indexed", "library_not_found", "document_index_failed"},
    "undo": {"document_index_failed", "library_not_found"},
    "unindex": {"unindexed", "library_not_found"},
    "delete": {"deleted", "not_this_library"},
}


def _run(session, world, step: str, outcome: dict, hook: Callable[[str], None]) -> None:
    _CURRENT.session = session
    unwatch = session.watch(hook)
    try:
        with in_space(world.tenant, OWNER):
            outcome[step] = STEPS[step](session, world)
    except BaseException as exc:  # noqa: BLE001 - said by the check below
        outcome[step] = exc
    finally:
        unwatch()


def _schedule(world, first: str, second: str | None, at: int | None) -> tuple[dict, int]:
    """A runs *first*, stopping before its call number *at* (None: never)
    while B runs *second* (None: no B); returns both outcomes and A's call
    count."""
    a, b = _Session(world, "A"), _Session(world, "B")
    outcomes: dict[str, Any] = {}
    moved = [time.monotonic()]
    b_done = threading.Event()

    def b_hook(_name: str) -> None:
        moved[0] = time.monotonic()

    def run_b() -> None:
        try:
            if second is not None:
                _run(b, world, second, outcomes.setdefault("B", {}), b_hook)
        finally:
            b_done.set()

    thread = threading.Thread(target=run_b, name="session-B", daemon=True)
    calls = [0]

    def start_b_and_wait() -> None:
        moved[0] = time.monotonic()
        thread.start()
        while not b_done.wait(0.02):
            if time.monotonic() - moved[0] > _STILL:
                return  # B waits on a lock A holds: A goes on

    def a_hook(_name: str) -> None:
        if calls[0] == at:
            start_b_and_wait()
        calls[0] += 1

    try:
        _run(a, world, first, outcomes.setdefault("A", {}), a_hook)
        if not thread.is_alive() and not b_done.is_set():
            start_b_and_wait()  # A made fewer calls than *at*: B after A
        thread.join(timeout=120)
        assert not thread.is_alive(), "session B never finished"
        _no_transaction_left(world, a, b)
    finally:
        a.close()
        b.close()
    return outcomes, calls[0]


# ── what every schedule must leave ───────────────────────────────────────


def _write_lock_free(path: Path) -> bool:
    other = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


def _no_transaction_left(world, *sessions) -> None:
    for session in sessions:
        conn = session.store._conn
        assert conn is None or not conn.in_transaction, f"session {session.name}'s Knowledge transaction"
        if world.backend == "sqlite":
            assert not session.repository._conn.in_transaction, f"session {session.name}'s Documents transaction"
        session.store.count_chunks("docs")  # both of its stores still answer
        with in_space(world.tenant, OWNER):
            session.repository.list_indexed_libraries(tenant_id=world.tenant,
                                                      document_id=DocumentId(world.documents_ids["A"]))
    assert _write_lock_free(world.knowledge), "knowledge.db's write lock is held"
    if world.backend == "sqlite":
        assert _write_lock_free(world.documents), "documents.db's write lock is held"
    else:
        from kazma_core.db.postgres_pool import get_postgres_pool

        with tests_own(), get_postgres_pool().connection() as conn:
            row = conn.execute("SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory'").fetchone()
            held = row["n"] if isinstance(row, dict) else row[0]
        assert held == 0, f"{held} advisory lock(s) still held"


def _knowledge_rows(world, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(world.knowledge, isolation_level=None)
    try:
        return [tuple(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _disagreements(world, *, c_may_be_missing: bool) -> list[str]:
    """Where the two stores disagree, read on connections of their own."""
    found: list[str] = []
    library = _knowledge_rows(world, "SELECT created_at FROM knowledge_libraries WHERE id = 'docs'")
    if _knowledge_rows(world, "SELECT 1 FROM knowledge_library_closures"):
        found.append("a closure is left")
    searchable = {chunk for (chunk,) in _knowledge_rows(
        world, "SELECT id FROM knowledge_chunks WHERE active = 1 AND tombstoned = 0")}
    keyword = {chunk for (chunk,) in _knowledge_rows(world, "SELECT chunk_id FROM knowledge_chunks_fts")}
    if keyword != searchable:
        found.append(f"the keyword index holds {sorted(keyword ^ searchable)} beside the searchable chunks")
    repository = _repository(world.backend, world.documents)
    try:
        with tests_own():
            for name, document in world.documents_ids.items():
                recorded = {knowledge_chunk_id("docs", row.id) for row in repository.list_document_chunks(
                    tenant_id=world.tenant, library_id="docs", document_id=DocumentId(document))}
                held = {chunk for (chunk,) in _knowledge_rows(
                    world, "SELECT id FROM knowledge_chunks WHERE document_id = ? AND active = 1 AND tombstoned = 0",
                    (document,))}
                if not library and recorded:
                    found.append(f"{name} is recorded in a library that is gone")
                elif recorded != held and not (name == "C" and c_may_be_missing and not held):
                    found.append(f"{name}: recorded {sorted(recorded)}, searchable {sorted(held)}")
    finally:
        repository.close()
    return found


def _reconciled(world) -> dict:
    session = _Session(world, "check")
    try:
        with in_space(world.tenant, OWNER):
            return session.documents.reconcile_index(tenant_id=world.tenant)
    finally:
        session.close()


def _settled(world) -> list[str]:
    """One reconcile, then: everything agrees, a second reconcile has
    nothing to do, and a library made again gets none of the old text."""
    first = _reconciled(world)
    problems = [f"the reconcile failed: {first['failed']}"] if first["failed"] or first["conflict"] else []
    problems += _disagreements(world, c_may_be_missing=False)
    second = _reconciled(world)
    busy = {key: second[key] for key in ("reindexed", "taken_out", "mismatched", "conflict", "failed",
                                         "library_missing", "extra", "orphaned") if second[key]}
    if busy:
        problems.append(f"a second reconcile still had work: {busy}")
    if not _knowledge_rows(world, "SELECT 1 FROM knowledge_libraries WHERE id = 'docs'"):
        session = _Session(world, "again")
        try:
            token = set_current_tenant_id(world.tenant)
            try:
                session.store.create_library("docs", "Made again")
            finally:
                reset_current_tenant_id(token)
        finally:
            session.close()
        again = _reconciled(world)
        if again["reindexed"] or _knowledge_rows(world, "SELECT 1 FROM knowledge_chunks"):
            problems.append(f"a library made again took old text: {again['reindexed']}")
    return problems


def _said(step: str, outcome: Any) -> bool:
    if step == "reconcile":
        allowed = {"reconciled conflict=0 failed=", "reconciled conflict=0 failed=library_not_found",
                   "reconciled conflict=0 failed=document_index_failed"}
        return isinstance(outcome, str) and outcome in allowed
    return isinstance(outcome, str) and outcome in SAID[step]


@pytest.mark.parametrize(("first", "second"), PAIRS, ids=[f"{a}-then-{b}" for a, b in PAIRS])
def test_two_sessions_interleaved_leave_both_stores_agreeing(backend, tmp_path, monkeypatch, first, second):
    _wire(monkeypatch)
    calls = _counted(tmp_path, backend, first, second)
    assert calls >= 3, f"{first} made {calls} store call(s): the schedules went blind"
    problems: list[str] = []
    for at in range(calls + 1):
        problems += _one_schedule(tmp_path, backend, first, second, at)
    assert problems == [], "\n".join(problems)


def _counted(tmp_path: Path, backend, first: str, second: str) -> int:
    """How many calls *first* makes into its stores, alone (B after it)."""
    world = _world(tmp_path, backend)
    try:
        return _schedule(world, first, second, None)[1]
    finally:
        shutil.rmtree(world.run, ignore_errors=True)


def _one_schedule(tmp_path: Path, backend, first: str, second: str, at: int, *, settle: bool = True) -> list[str]:
    """What one schedule left that it must not: a step's unsaid failure, the
    stores disagreeing, or (*settle*) anything one reconcile does not settle."""
    world = _world(tmp_path, backend)
    try:
        outcomes, _ = _schedule(world, first, second, at)
        where = f"{first} stopped before call {at}, {second} ran there"
        problems = [f"{where}: {step} answered {outcomes[role][step]!r}"
                    for role, step in (("A", first), ("B", second)) if not _said(step, outcomes[role][step])]
        c_missing = "reconcile" not in (first, second)
        problems += [f"{where}: {p}" for p in _disagreements(world, c_may_be_missing=c_missing)]
        if settle:
            problems += [f"{where}, then reconciled: {p}" for p in _settled(world)]
        return problems
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(world.run, ignore_errors=True)


# ── the harness sees what it is for ──────────────────────────────────────


def test_negative_control_a_delete_that_forgets_the_records_left_is_caught(backend, tmp_path, monkeypatch):
    """The delete as it was at de8be1213 (only the library's searchable
    documents told): C's record -- a record whose chunks the library does not
    hold, the state the re-check's stopped delete left -- stays in a library
    that is gone, and the harness says so."""
    _wire(monkeypatch)
    monkeypatch.setattr(knowledge_lifecycle, "_with_records_left", lambda service, library_id, documents, held: documents)
    world = _world(tmp_path, backend)
    outcomes, _ = _schedule(world, "delete", None, None)
    assert outcomes["A"]["delete"] == "deleted"
    assert "C is recorded in a library that is gone" in _disagreements(world, c_may_be_missing=True)


def test_negative_control_an_undo_by_version_is_caught(backend, tmp_path, monkeypatch):
    """The undo as it was at de8be1213 (by version ids): with chunk sizes
    changed for the undo's own publication of B's recorded version again,
    the library keeps the new chunks under a record of the old ones -- and
    the harness says so."""
    from dataclasses import replace

    from tests.test_knowledge_publication_identity import _undo_by_version

    _wire(monkeypatch)
    world = _world(tmp_path, backend)
    world.v2 = world.b1  # the publication is of a recorded version, again
    world.config = replace(world.config, indexing_chunk_tokens=6, indexing_overlap_tokens=1)
    monkeypatch.setattr(DocumentKnowledgeAdapter, "_withdraw",
                        lambda self, document, **kw: _undo_by_version(self, document, **kw))
    outcomes, _ = _schedule(world, "undo", None, None)
    assert outcomes["A"]["undo"] == "document_index_failed"
    assert any(p.startswith("B: recorded") for p in _disagreements(world, c_may_be_missing=True))


def _caught_only_interleaved(tmp_path: Path, backend, first: str, second: str, wanted: str) -> list[int]:
    """The stops of *first* at which *second* leaves a disagreement naming
    *wanted*; none when either runs whole before the other."""
    calls = _counted(tmp_path, backend, first, second)
    caught = [at for at in range(calls + 1)
              if any(wanted in p for p in _one_schedule(tmp_path, backend, first, second, at, settle=False))]
    assert 0 not in caught and calls not in caught, "a serial order shows it: the control proves nothing"
    return caught


def test_negative_control_an_undo_that_puts_back_blindly_is_caught_interleaved(backend, tmp_path, monkeypatch):
    """The undo as it was at 0f8fc9a4a (the cached version put back whatever
    happened meanwhile), an unindex run while the publication waits for its
    record: the removed text is back, unrecorded. Only an interleaving shows
    it, and the harness finds that interleaving."""
    from tests.test_knowledge_failed_step_leaves_nothing import _blind_undo

    _wire(monkeypatch)
    monkeypatch.setattr(DocumentKnowledgeAdapter, "_withdraw",
                        lambda self, document, **kw: _blind_undo(self, document, **kw))
    assert _caught_only_interleaved(tmp_path, backend, "undo", "unindex", "A: recorded []")


def test_negative_control_a_delete_open_to_documents_is_caught_interleaved(backend, tmp_path, monkeypatch):
    """The delete that does not close the library (as before 136ec6a81): a
    document published after its reads is removed with the library and its
    record left behind -- found at the stops between the delete's reads and
    its removal."""
    _wire(monkeypatch)
    monkeypatch.setattr(KnowledgeStore, "closed_to_documents", lambda self, *a, **kw: contextlib.nullcontext())
    assert _caught_only_interleaved(tmp_path, backend, "delete", "publish_new",
                                    "D is recorded in a library that is gone")


def test_the_steps_meet_in_both_roles():
    roles = {step: {"A": False, "B": False} for step in STEPS}
    for first, second in PAIRS:
        roles[first]["A"] = roles[second]["B"] = True
    assert all(all(seen.values()) for seen in roles.values()), roles
    with pytest.raises(DocumentIngestionError):
        DocumentIngestionService._result_payload(SimpleNamespace(ok=False, code="x", message="y",
                                                                 to_dict=lambda: {}))
