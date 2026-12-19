"""Every Knowledge transaction ends whole or leaves no trace, whichever step fails.

The class of the seventh outside re-check, Part 1: a step that failed part
way left state behind -- a refused verification read made the undo put
removed text back, a refused insert put back a version never recorded, a
refused snapshot ``COMMIT`` left a transaction open that kept serving
removed text. Each transaction the round-4 to round-7 Knowledge fixes added
-- the generation checks, the closures, the record's question to the
library (``still_published``), the snapshot read (``held_chunk_ids``), the
unindex's mark (tombstones) -- and the undo added since
(``withdraw_document_publication``, ``while_index_record_held``) is run here
once whole, its statements on both databases counted (knowledge.db and
documents.db, the library's answers inside a Documents transaction too),
then once per statement with that statement failing, and once more with the
rollback after the failure failing as well.

Each time: no connection holds a transaction, both write locks are free,
both stores still answer, and the two databases hold what they held before
or what the whole step leaves -- for a step of several transactions (a
library delete) what one of its commits left. Two steps have a documented
recovery, run here before the check: a closure whose removal failed is
cleared by ``clear_closures_left_behind``, and an unindex whose Documents
mark failed is finished by ``finish_unindex`` (the index reconcile's call).

The negative controls run the same harness on the endings of 0f8fc9a4a: a
rollback that does not check its own failure (``if in_transaction:
ROLLBACK``) and a snapshot read ended by a ``COMMIT``: both are caught. (The
undo that put the cached version back blindly is wrong only when another
writer acts between the publication and its record: the real-process
schedules of ``tests/test_knowledge_failed_step_leaves_nothing.py`` catch it.)
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.documents.indexer import chunk_document_ir
from kazma_core.documents.knowledge import DocumentKnowledgeAdapter
from kazma_core.documents.repository import DocumentRepository
from kazma_core.stores.knowledge import KnowledgeStore
from kazma_core.stores.knowledge_index import KnowledgeIndex
from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id

from tests.test_document_knowledge_phase6 import _config, _NoVector, _setup
from tests.test_knowledge_document_admission import _document_ir

TENANT = "tenant-a"
PAGE = "https://example.com/valves"
_RUNS = count()


# ── a connection that fails its n-th statement ───────────────────────────


class _Injected(sqlite3.OperationalError):
    """The failure this harness injects."""


class _Faults:
    """Counts the statements of both stores' connections, in order, and
    raises in the one numbered *fail_at* -- before SQLite runs it, as a
    statement refused there would. With *rollback_fails*, the ``ROLLBACK``
    that follows the injected failure raises too. *on_commit* is called
    after each ``COMMIT`` that went through (the whole run's states)."""

    def __init__(self, fail_at: int | None = None, *, rollback_fails: bool = False,
                 on_commit: Callable[[], None] | None = None) -> None:
        self.fail_at = fail_at
        self.rollback_fails = rollback_fails
        self.on_commit = on_commit
        self.statements: list[tuple[str, str]] = []
        self.injected = False
        self._rollback_refused = False

    def before(self, where: str, sql: str) -> None:
        verb = sql.split(None, 1)[0].upper() if sql.strip() else ""
        if self.injected and self.rollback_fails and verb == "ROLLBACK" and not self._rollback_refused:
            self._rollback_refused = True
            raise _Injected("injected: the rollback after the failure is refused too")
        self.statements.append((where, " ".join(sql.split())[:80]))
        if len(self.statements) - 1 == self.fail_at:
            self.injected = True
            raise _Injected(f"injected at statement {self.fail_at}: {where} {verb}")

    def after(self, sql: str) -> None:
        if self.on_commit is not None and sql.split(None, 1)[0].upper() == "COMMIT":
            self.on_commit()


class _Conn:
    """A store's connection with every statement passed through *faults*."""

    def __init__(self, real: sqlite3.Connection, faults: _Faults, where: str) -> None:
        self._real = real
        self._faults = faults
        self._where = where

    def execute(self, sql: str, *args: Any) -> Any:
        self._faults.before(self._where, sql)
        cursor = self._real.execute(sql, *args)
        self._faults.after(sql)
        return cursor

    def executemany(self, sql: str, *args: Any) -> Any:
        self._faults.before(self._where, sql)
        return self._real.executemany(sql, *args)

    def close(self) -> None:
        self._real.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


# ── the stores, copied fresh for every run ───────────────────────────────


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """Library "docs" in tenant-a holding a recorded document (v1) whose
    current version v2 is not indexed, a second document never indexed, and
    a web page; the files are copied for every run."""
    root = tmp_path_factory.mktemp("knowledge-template")
    repository, store, _index, adapter, document = _setup(root)
    v1 = _document_ir(repository, document, "Boiler pressure checks happen every spring", "v1")
    assert adapter.index_document_ir(v1, tenant_id=TENANT, actor_id="owner", library_id="docs").ok
    v2 = _document_ir(repository, document, "Turbine bearings are greased every month", "v2")
    other = repository.create_document(tenant_id=TENANT, owner_id="owner", title="Pump notes")
    fresh = _document_ir(repository, other, "Drainage pump seals are replaced yearly", "p1")
    token = set_current_tenant_id(TENANT)
    try:
        store.publish_page("docs", PAGE, [{"content": "Valve torque table for the north loop", "chunk_index": 0,
                                           "document_title": "Valves", "section_header": "Torque"}])
    finally:
        reset_current_tenant_id(token)
    generation = store.library_generation("docs")
    store.close()
    repository.close()
    return SimpleNamespace(root=root, v1=v1, v2=v2, fresh=fresh, generation=generation)


def _world(template, tmp_path: Path) -> SimpleNamespace:
    run = tmp_path / f"run-{next(_RUNS)}"
    shutil.copytree(template.root, run)
    repository = DocumentRepository(run / "documents.db", tenant_quota_bytes=100_000)
    store = KnowledgeStore(str(run / "settings.db"))
    index = KnowledgeIndex(store=store)
    index._vector_stores["docs"] = _NoVector()
    adapter = DocumentKnowledgeAdapter(
        repository=repository, knowledge_store=store, knowledge_index=index,
        config=_config(run, indexing_chunk_tokens=24, indexing_overlap_tokens=4))
    return SimpleNamespace(run=run, repository=repository, store=store, index=index, adapter=adapter,
                           v1=template.v1, v2=template.v2, fresh=template.fresh, generation=template.generation)


def _close(world) -> None:
    world.store.close()
    world.repository.close()


def _rows(path: Path, sql: str) -> tuple:
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        return tuple(tuple(row) for row in conn.execute(sql).fetchall())
    finally:
        conn.close()


def _state(world) -> tuple:
    """What the two databases hold, read on connections of their own: the
    libraries, the searchable chunks, the chunks still holding text, the
    keyword index, the closures, the missing-page records and the Documents
    store's chunk records."""
    knowledge, documents = world.run / "settings.db", world.run / "documents.db"
    return (
        _rows(knowledge, "SELECT id, created_at FROM knowledge_libraries ORDER BY id"),
        _rows(knowledge, "SELECT id FROM knowledge_chunks WHERE active = 1 AND tombstoned = 0 ORDER BY id"),
        _rows(knowledge, "SELECT id FROM knowledge_chunks WHERE content != '' ORDER BY id"),
        _rows(knowledge, "SELECT chunk_id FROM knowledge_chunks_fts ORDER BY chunk_id"),
        _rows(knowledge, "SELECT library_id, generation FROM knowledge_library_closures ORDER BY 1, 2"),
        _rows(knowledge, "SELECT library_id, source_url, sightings FROM knowledge_pages_gone ORDER BY 1, 2"),
        _rows(documents, "SELECT library_id, document_id, version_id, id, active, index_status "
                         "FROM document_chunks ORDER BY 1, 2, 3, 4"),
    )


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


# ── the steps ────────────────────────────────────────────────────────────


def _payload(world, ir) -> list[dict[str, Any]]:
    record = world.repository.get_document(tenant_id=TENANT, document_id=ir.document_id)
    return [chunk.to_knowledge_dict(library_id="docs", title=record.title)
            for chunk in chunk_document_ir(ir, world.adapter.config)]


def _provisional(world, ir) -> dict[str, Any]:
    """*ir* written into the library and not recorded: a publication whose
    record is still to come (or failed)."""
    version = world.repository.get_version(tenant_id=TENANT, version_id=ir.version_id)
    previous = world.store.get_document_chunks(tenant_id=TENANT, library_id="docs",
                                               document_id=str(ir.document_id))
    publication = world.index.publish_document_version(
        tenant_id=TENANT, library_id="docs", document_id=str(ir.document_id), version_id=str(ir.version_id),
        source_sha256=version.source_sha256, chunks=_payload(world, ir))
    assert publication["published"]
    return {"publication": publication, "previous": previous}


def _closed_and_opened(world, prepared) -> None:
    with world.store.closed_to_documents("docs", world.generation):
        pass


def _delete(world, prepared) -> None:
    token = set_current_tenant_id(TENANT)
    try:
        world.store.delete_library("docs", generation=world.generation)
    finally:
        reset_current_tenant_id(token)


def _page(world, prepared) -> None:
    world.store.publish_page("docs", PAGE, [{"content": "Valve torque table, revised", "chunk_index": 0}],
                             generation=world.generation)


def _record(world, prepared) -> None:
    """A publication's record, inside the document's hold as the product writes it."""
    ir = world.v2
    with world.repository.holding_document_index(tenant_id=TENANT, document_id=ir.document_id):
        world.repository.record_indexed_version(
            tenant_id=TENANT, library_id="docs", document_id=ir.document_id, version_id=ir.version_id,
            chunks=list(chunk_document_ir(ir, world.adapter.config)),
            still_published=lambda ids: world.adapter._searchable_now(
                "docs", ids, generation=prepared["publication"]["generation"]))


def _withdraw(world, prepared, *, restore: bool) -> None:
    world.store.withdraw_document_publication(
        tenant_id=TENANT, library_id="docs", document_id=str(world.v2.document_id),
        generation=prepared["publication"]["generation"], publication=prepared["publication"]["publication"],
        restore=prepared["previous"] if restore else None, whole_document=not restore)


def _unindexed_in_knowledge(world) -> dict[str, Any]:
    world.store.unindex_document(tenant_id=TENANT, library_id="docs", document_id=str(world.v1.document_id))
    return {}


def _held_ids(world) -> dict[str, Any]:
    return {"ids": [row["id"] for row in world.store.get_document_chunks(
        tenant_id=TENANT, library_id="docs", document_id=str(world.v1.document_id))]}


def _index(ir_of: Callable[[Any], Any], world, prepared) -> None:
    world.adapter.index_document_ir(ir_of(world), tenant_id=TENANT, actor_id="owner", library_id="docs")


def _finish_unindex(world) -> None:
    """The index reconcile's recovery of an unindex whose mark failed: by
    the order both stores keep (``ingestion._index_repair``), inside the
    document's hold."""
    from kazma_core.documents.ingestion import _index_repair

    with world.adapter.holding(TENANT, world.v1.document_id):
        rows = world.repository.list_document_chunks(tenant_id=TENANT, library_id="docs",
                                                     document_id=world.v1.document_id)
        held = world.store.document_state(tenant_id=TENANT, library_id="docs", document_id=str(world.v1.document_id))
        if rows and _index_repair("docs", rows, held) == "finish_unindex":
            world.adapter.finish_unindex(tenant_id=TENANT, library_id="docs", document_id=world.v1.document_id,
                                         sequence=held.withdrawn)


def _mark(world) -> None:
    """An unindex's mark, inside the document's hold as the product writes it."""
    with world.adapter.holding(TENANT, world.v1.document_id):
        world.adapter._mark_unindexed(TENANT, world.v1.document_id, "docs")


@dataclass(frozen=True)
class Step:
    name: str
    run: Callable[[Any, dict[str, Any]], Any]
    prepare: Callable[[Any], dict[str, Any]] = lambda world: {}
    #: Every commit of the step is a state it may stop at (a library delete
    #: is bounded batches); otherwise only before and the whole step.
    commits: bool = False
    #: The documented recovery from a stop part way, run before the check.
    recover: Callable[[Any], Any] | None = None


STEPS = [
    Step("held_chunk_ids", lambda w, p: w.store.held_chunk_ids("docs", p["ids"], generation=w.generation),
         prepare=_held_ids),
    Step("library_document_ids", lambda w, p: w.store.library_document_ids("docs", generation=w.generation)),
    Step("closed_to_documents", _closed_and_opened, recover=lambda w: w.store.clear_closures_left_behind()),
    Step("unindex_document", lambda w, p: w.store.unindex_document(
        tenant_id=TENANT, library_id="docs", document_id=str(w.v1.document_id), generation=w.generation)),
    Step("delete_library", _delete, commits=True),
    Step("publish_page", _page),
    Step("page_gone", lambda w, p: w.store.page_gone("docs", PAGE, 410, generation=w.generation)),
    Step("withdraw_restoring", partial(_withdraw, restore=True), prepare=lambda w: _provisional(w, w.v2)),
    Step("withdraw_taking_out", partial(_withdraw, restore=False), prepare=lambda w: _provisional(w, w.v2)),
    Step("record_indexed_version", _record, prepare=lambda w: _provisional(w, w.v2)),
    Step("tombstone_document_chunks", lambda w, p: _mark(w), prepare=_unindexed_in_knowledge),
    Step("while_index_record_held", lambda w, p: w.repository.while_index_record_held(
        tenant_id=TENANT, library_id="docs", document_id=w.v1.document_id, act=lambda recorded: recorded)),
    Step("index_a_new_version", partial(_index, lambda w: w.v2)),
    Step("index_a_first_publication", partial(_index, lambda w: w.fresh)),
    Step("unindex_through_the_adapter", lambda w, p: w.adapter.unindex_document(
        tenant_id=TENANT, actor_id="owner", library_id="docs", document_id=w.v1.document_id),
         recover=_finish_unindex),
]


def _install(world, faults: _Faults) -> None:
    world.store._get_conn()
    world.store._conn = _Conn(world.store._conn, faults, "knowledge")
    world.repository._conn = _Conn(world.repository._conn, faults, "documents")


def _whole(template, tmp_path: Path, step: Step) -> tuple[tuple, tuple, list[tuple], list[tuple[str, str]]]:
    """The step run whole: its states before and after, after each commit,
    and its statements."""
    world = _world(template, tmp_path)
    try:
        prepared = step.prepare(world)
        before = _state(world)
        commits: list[tuple] = []
        faults = _Faults(on_commit=lambda: commits.append(_state(world)))
        _install(world, faults)
        step.run(world, prepared)
        return before, _state(world), commits, faults.statements
    finally:
        _close(world)


def _left_behind(template, tmp_path: Path, step: Step, fail_at: int, rollback_fails: bool,
                 allowed: list[tuple]) -> str | None:
    """What one run with statement *fail_at* failing left behind, or None."""
    world = _world(template, tmp_path)
    try:
        prepared = step.prepare(world)
        faults = _Faults(fail_at, rollback_fails=rollback_fails)
        _install(world, faults)
        try:
            step.run(world, prepared)
        except Exception:  # noqa: BLE001 - the failure is the step's to say; what it left is checked
            pass
        if not faults.injected:
            return f"statement {fail_at} was never reached"
        knowledge = world.store._conn
        if knowledge is not None and knowledge.in_transaction:
            return "the Knowledge connection still holds a transaction"
        if world.repository._conn.in_transaction:
            return "the Documents connection still holds a transaction"
        for name in ("settings.db", "documents.db"):
            if not _write_lock_free(world.run / name):
                return f"{name}'s write lock is still held"
        world.store.count_chunks("docs")  # both stores still answer
        world.repository.list_indexed_libraries(tenant_id=TENANT, document_id=world.v1.document_id)
        if step.recover is not None:
            step.recover(world)
        state = _state(world)
        if state not in allowed:
            return f"left a state that is neither before nor a whole step: {state}"
        return None
    finally:
        _close(world)


def _problems(template, tmp_path: Path, step: Step) -> tuple[int, list[str]]:
    before, after, commits, statements = _whole(template, tmp_path, step)
    allowed = [before, after, *(commits if step.commits else [])]
    found = []
    for fail_at, (where, sql) in enumerate(statements):
        for rollback_fails in (False, True):
            problem = _left_behind(template, tmp_path, step, fail_at, rollback_fails, allowed)
            if problem is not None:
                found.append(f"{step.name}: statement {fail_at} ({where}: {sql}) failing"
                             f"{' and its rollback' if rollback_fails else ''}: {problem}")
    return len(statements), found


@pytest.mark.parametrize("step", STEPS, ids=[step.name for step in STEPS])
def test_a_transaction_ends_whole_or_leaves_nothing_whichever_statement_fails(template, tmp_path, step):
    statements, problems = _problems(template, tmp_path, step)
    assert statements >= 2, f"{step.name}: the harness counted no statements -- it went blind"
    assert problems == [], "\n".join(problems)


def test_the_steps_reach_both_stores_and_every_check():
    """Not blind: the steps run the transactions the class is about, on
    both databases, the library's answers inside the Documents ones too."""
    names = {step.name for step in STEPS}
    assert {"held_chunk_ids", "library_document_ids", "closed_to_documents", "unindex_document",
            "delete_library", "record_indexed_version", "tombstone_document_chunks",
            "withdraw_restoring", "withdraw_taking_out", "while_index_record_held",
            "index_a_new_version", "unindex_through_the_adapter"} <= names


def test_the_record_asks_the_library_inside_its_transaction(template, tmp_path):
    """The record's statements interleave: the library is read (knowledge)
    between the record's BEGIN and its COMMIT (documents) -- so a failure of
    that read is one of the failures the harness injects."""
    step = next(step for step in STEPS if step.name == "record_indexed_version")
    _before, _after, _commits, statements = _whole(template, tmp_path, step)
    places = [where for where, _sql in statements]
    begin = next(i for i, (where, sql) in enumerate(statements) if where == "documents" and sql.startswith("BEGIN"))
    commit = max(i for i, (where, sql) in enumerate(statements) if where == "documents" and sql == "COMMIT")
    assert "knowledge" in places[begin:commit]


# ── negative controls: the harness catches what it is for ────────────────


def _old_rollback(store, conn) -> None:
    """How a failed Knowledge transaction ended at 0f8fc9a4a: a rollback
    whose own failure leaves the transaction open on the shared connection."""
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def test_negative_control_a_rollback_that_does_not_check_itself_is_caught(template, tmp_path, monkeypatch):
    monkeypatch.setattr(KnowledgeStore, "_rollback_or_discard", _old_rollback)
    step = next(step for step in STEPS if step.name == "unindex_document")
    _statements, problems = _problems(template, tmp_path, step)
    assert any("still holds a transaction" in problem and "its rollback" in problem for problem in problems)


def _commit_ending(store, conn) -> None:
    """How the snapshot read of ``held_chunk_ids`` ended at 0f8fc9a4a:
    ``COMMIT``, nothing done when it raises."""
    if conn.in_transaction:
        conn.execute("COMMIT")


def test_negative_control_a_snapshot_ended_by_a_commit_is_caught(template, tmp_path, monkeypatch):
    monkeypatch.setattr(KnowledgeStore, "_rollback_or_discard", _commit_ending)
    step = next(step for step in STEPS if step.name == "held_chunk_ids")
    _statements, problems = _problems(template, tmp_path, step)
    assert any("(knowledge: COMMIT) failing:" in problem and "still holds a transaction" in problem
               for problem in problems), problems
