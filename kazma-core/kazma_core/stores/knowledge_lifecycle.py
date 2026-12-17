"""What deleting a Knowledge Library takes with it, and who may use one.

One place for the library's lifecycle, called by every surface that deletes
a library (the Web API, the agent's tool):

- **A running crawl stops the delete** (Knowledge audit KB-E02): the crawl
  owns the library, and a delete under it left every later page write to
  fail -- reported as "unchanged" -- while the crawl kept fetching.
  :class:`KnowledgeLibraryBusy` answers; the crawl itself also stops at the
  next page when its library is gone.
- **The Documents platform is told** (KB-E08): every document the library
  holds is unindexed from it through the Documents service, as the
  document's owner, so the documents store no longer records it as
  searchable there. A library holding documents is not deleted while the
  Documents service cannot be told (:class:`KnowledgeDocumentsUnavailable`).
- **Every copy goes** (KB-E08): the chunks and their keyword-index rows
  (in bounded batches), then the meaning vectors (its collection) and the
  fetched pages kept with it (``knowledge_provenance/<library>``). The
  copies outside knowledge.db are owed their removal before anything goes
  (``KnowledgeStore.owe_removal``) and cleared only once confirmed gone; a
  copy that could not be removed is said in the answer (``complete`` False,
  ``pending``) and retried by every repair pass
  (:func:`finish_owed_removals`) until it is. The memory copies an older
  build made are retired by Memory's sweep (M04); nothing writes them any
  more.

The Knowledge Library works on a single-operator install (decision D1,
KB-S04): libraries, chunks and crawl jobs are not separated per user, so an
install with platform users refuses every Knowledge surface with
:data:`MULTI_USER_REFUSAL` until per-user libraries are built.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

__all__ = [
    "MULTI_USER_REFUSAL",
    "NO_SPACE_REFUSAL",
    "KnowledgeDocumentsUnavailable",
    "KnowledgeLibraryBusy",
    "delete_library",
    "finish_owed_removals",
    "kb_refusal",
]

logger = logging.getLogger(__name__)

MULTI_USER_REFUSAL = (
    "The Knowledge Library works on a single-operator install. This install has "
    "platform users, and libraries are not separated per user yet, so the Knowledge "
    "Library is off here."
)


#: Spaces enforced and the work tied to no space (a chat app's ``/kb`` before
#: its chats are bound to one, stage 3): a library would belong to no one.
NO_SPACE_REFUSAL = (
    "The Knowledge Library works inside a space, and this chat is not tied to one yet."
)


class KnowledgeLibraryBusy(RuntimeError):
    """A crawl owns the library; the delete waits for it (KB-E02)."""

    def __init__(self, library_id: str, jobs: list[str]) -> None:
        super().__init__(f"A crawl of library {library_id!r} is running; delete it when the crawl finishes.")
        self.library_id = library_id
        self.jobs = jobs


class KnowledgeDocumentsUnavailable(RuntimeError):
    """The library holds documents and the Documents platform could not be
    told it is going (KB-E08)."""


def kb_refusal() -> str | None:
    """Why the Knowledge Library refuses this work, or None.

    Once Spaces is enforced, libraries, their chunks, vectors, fetched pages
    and crawls belong to a space (S1-13): work bound to a space is served
    there, and work bound to none is refused (:data:`NO_SPACE_REFUSAL`).
    Otherwise the older multi-user mode keeps its refusal
    (:data:`MULTI_USER_REFUSAL`, the shared single-operator rule; a check
    that cannot answer refuses). Blocking: async callers use
    ``asyncio.to_thread``."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if spaces_enforced():
        return None if current_scope() is not None else NO_SPACE_REFUSAL
    from kazma_core.security.single_operator import single_operator_refusal

    return single_operator_refusal(MULTI_USER_REFUSAL)


def delete_library(library_id: str) -> dict[str, Any]:
    """Delete a library and everything derived from it. Blocking.

    Returns ``{"deleted": bool, "documents": n, "provenance_removed": bool,
    "complete": bool, "pending": [...]}``; ``deleted`` False means no such
    library. ``complete`` False names in ``pending`` each copy
    (:data:`~kazma_core.stores.knowledge.REMOVAL_COPIES`) that could not be
    removed yet: it is owed, and every repair pass retries it. Raises
    :class:`KnowledgeLibraryBusy` while a crawl owns it and
    :class:`KnowledgeDocumentsUnavailable` when its documents could not be
    unindexed through the Documents platform.
    """
    from kazma_core.stores.knowledge import get_knowledge_store
    from kazma_core.stores.knowledge_index import get_knowledge_index
    from kazma_core.stores.knowledge_ingest import delete_provenance
    from kazma_core.web_acquire.crawl_jobs import active_for_library

    store = get_knowledge_store()
    generation = store.library_generation(library_id)
    if generation is None:
        return {"deleted": False, "documents": 0, "provenance_removed": True, "complete": True, "pending": []}
    running = active_for_library(library_id)
    if running:
        raise KnowledgeLibraryBusy(library_id, running)
    documents = store.library_document_ids(library_id)
    if documents:
        _unindex_documents(library_id, documents)
    # Owed before anything goes: a process that dies part way leaves the
    # rest to the repair pass, never to no one.
    store.owe_removal(library_id, "fetched_pages", generation)
    deleted = get_knowledge_index().delete_library(library_id)  # rows, then vectors (owed there)
    removed = delete_provenance(library_id)
    if removed:
        store.removal_done(library_id, "fetched_pages")
    crawls = _forget_finished_crawls(library_id)
    pending = [row["copy"] for row in store.removals_owed(library_id)]
    if pending:
        logger.warning("[knowledge] library %s deleted, but %s could not be removed yet; every repair pass "
                       "tries again", library_id, " and ".join(pending))
    logger.info("[knowledge] library %s deleted (%d document(s) unindexed, fetched pages %s, "
                "%s finished crawl(s) removed)", library_id, len(documents),
                "removed" if removed else "NOT removed", "?" if crawls is None else crawls)
    return {"deleted": deleted, "documents": len(documents), "provenance_removed": removed,
            "crawl_jobs_removed": crawls, "complete": not pending, "pending": pending}


#: How long a removal of a library that still exists is taken for a delete
#: in flight; owed longer, its delete died before the library's rows went.
_IN_FLIGHT_S = 3600.0


def _owed_since_long_ago(since: str) -> bool:
    from datetime import UTC, datetime

    try:
        started = datetime.fromisoformat(since)
    except ValueError:
        return True
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return (datetime.now(UTC) - started).total_seconds() >= _IN_FLIGHT_S


def finish_owed_removals(index: Any, report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Remove the copies deletes still owe; run by every repair pass after
    the vector backfill (whose *report* it reads). Blocking.

    For each owed copy, by what exists now under the library's id:

    - the same library: a delete still running (left alone), or one whose
      process died before the rows went (owed for longer than
      :data:`_IN_FLIGHT_S`): nothing is owed, the library is still here;
    - none: the collection is dropped, the folder removed;
    - another library made since under the same id: its collection and
      folder are its own now, so only what it does not hold goes -- vectors
      with no chunk behind them (the backfill removes those, so the vectors
      are done once it measured that library without failing), and fetched
      copies of pages it does not hold (``reconcile_provenance``).

    Returns ``{"finished": n, "owed": [{library_id, copy, attempts, error}]}``.
    A copy still owed is a WARNING at its first failed retry (each delete
    already said it), INFO after.
    """
    from kazma_core.stores.knowledge_ingest import delete_provenance, reconcile_provenance

    store = index.store
    coverage = (report or {}).get("coverage") or {}
    failed_libraries = (report or {}).get("failed") or {}
    out: dict[str, Any] = {"finished": 0, "owed": []}
    for row in store.removals_owed():
        library_id, copy = row["library_id"], row["copy"]
        current = store.library_generation(library_id)
        error = ""
        try:
            if current is not None and current == row["generation"]:
                if not _owed_since_long_ago(row["since"]):
                    continue  # the delete that owes it is still running
                done = True
            elif copy == "vectors":
                if current is None:
                    done = index.drop_vectors(library_id)
                    error = "" if done else "the vector store could not drop the collection yet"
                else:
                    done = library_id in coverage and library_id not in failed_libraries
                    error = "" if done else "waiting for the repair pass to measure the library made again"
            else:
                done = (delete_provenance(library_id) if current is None
                        else reconcile_provenance(store, library_id))
                error = "" if done else "the fetched pages could not be removed yet"
        except (sqlite3.Error, OSError) as exc:  # one copy's failure never stops the others
            done, error = False, f"{type(exc).__name__}: {exc}"
        if done:
            store.removal_done(library_id, copy)
            out["finished"] += 1
            continue
        attempts = store.removal_failed(library_id, copy, error)
        logger.log(logging.WARNING if attempts == 1 else logging.INFO,
                   "[knowledge] %s of deleted library %s still not removed (attempt %d): %s",
                   copy, library_id, attempts, error)
        out["owed"].append({"library_id": library_id, "copy": copy, "attempts": attempts, "error": error})
    if out["finished"]:
        logger.info("[knowledge] %d owed removal(s) of deleted libraries finished", out["finished"])
    return out


def _forget_finished_crawls(library_id: str) -> int | None:
    """The library's finished crawls leave the journal (none can resume a
    deleted library). A journal that cannot be written is a WARNING: the
    acquisition monitor already leaves a gone library's crawls unreported,
    and the job is evicted with the journal's other finished jobs."""
    from kazma_core.config_availability import _storage_failures
    from kazma_core.web_acquire.crawl_jobs import forget_library
    from kazma_core.web_acquire.result import AcquisitionError

    try:
        return forget_library(library_id)
    except (AcquisitionError, *_storage_failures()) as exc:
        logger.warning("[knowledge] library %s deleted, but its finished crawls stay in the "
                       "crawl journal: %s", library_id, type(exc).__name__)
        return None


def _unindex_documents(library_id: str, documents: list[tuple[str, str]]) -> None:
    try:
        from kazma_core.documents.ingestion import get_ingestion_service
        from kazma_core.documents.models import DocumentId

        service = get_ingestion_service()
        for tenant, document in documents:
            record = service.repository.get_document(tenant_id=tenant, document_id=DocumentId(document))
            if record is None:
                continue  # the documents store no longer knows it: nothing to tell
            service.unindex_document(tenant_id=tenant, actor_id=record.owner_id,
                                     document_id=document, library_id=library_id)
    except Exception as exc:
        raise KnowledgeDocumentsUnavailable(
            f"The library holds documents and the Documents platform could not be told: "
            f"{type(exc).__name__}"
        ) from exc
