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
  (:func:`finish_owed_removals`) until it is. Each removal is decided and
  done under the library's copies lock (``KnowledgeStore.copies``), by what
  exists at that moment, and checked again as one step with the removal
  (``CopiesHeld.removing``): a library made again under the id keeps what
  it holds, and one made again on the removing thread while the removal
  runs is refused before it writes (``CopiesBeingRemoved``). The memory
  copies an older build made are retired by Memory's sweep (M04); nothing
  writes them any more.
- **A delete acts on the library it read** (recheck 2 and 3, X1): the
  generation read first is carried through every step and checked where
  each step writes -- the documents lookup (one read with it), each
  document's unindex (inside its transaction, through the Documents
  platform), the rows it deletes (in every batch) and the finished crawls
  it forgets -- and the delete stops at the first step that finds another
  library. A delete delayed past another one, the library made again
  meanwhile, removed the new library by its id. The documents store's
  record of an unindexed document goes with its chunks: never for a
  publication the library holds searchable when the record is written
  (recheck 4, X1). The delete closes the library to new documents before
  it reads them, until its rows are gone: a document published after the
  read was removed with the library and its Documents record left behind.
  The closure is a row of knowledge.db, so a publication of every process
  is refused (recheck 5); one a dead process left is cleared once that
  process is provably gone (``KnowledgeStore.closed_to_documents``), never
  while its record cannot be read (recheck 6, B1). A publication whose
  chunks were written before the closure and whose Documents record comes
  after the delete took them out records nothing (``library_not_found``):
  the record asks the library inside its own transaction, serialized per
  document with the unindex's mark of it (recheck 6,
  ``documents.knowledge``).
- **What a delete still owes is where it is kept** (the eighth re-check): a
  delete that stopped part way -- one document's chunks taken out, its
  Documents record not marked -- left the record behind when retried, since
  it read only the documents the library holds searchable; it said it was
  complete, and the record put the text into a library made again under the
  id. Each attempt now also tells the Documents platform about every
  document the Documents store records as searchable in the library
  (``indexed_document_ids``), whenever the library holds or held a
  document's row, and removes nothing until every one is marked: the
  records themselves are the debt, read again at every retry, before or
  after a restart.

The Knowledge Library works on a single-operator install (decision D1,
KB-S04): libraries, chunks and crawl jobs are not separated per user, so an
install with platform users refuses every Knowledge surface with
:data:`MULTI_USER_REFUSAL` until per-user libraries are built.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import ExitStack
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
    from kazma_core.stores.knowledge import REMOVAL_COPIES, KnowledgeLibraryGone, get_knowledge_store
    from kazma_core.stores.knowledge_index import get_knowledge_index
    from kazma_core.stores.knowledge_ingest import clear_fetched_pages
    from kazma_core.web_acquire.crawl_jobs import active_for_library

    store = get_knowledge_store()
    generation = store.library_generation(library_id)
    if generation is None:
        pending = [row["copy"] for row in store.removals_owed(library_id)]
        return _NOT_THIS_LIBRARY | {"documents": 0, "complete": not pending, "pending": pending}
    running = active_for_library(library_id)
    if running:
        raise KnowledgeLibraryBusy(library_id, running)
    with ExitStack() as closed:
        try:
            # Closed to new documents first, then read: every document this
            # delete must tell the Documents platform about is in what it
            # reads, until the rows are gone (KnowledgeStore.closed_to_documents).
            closed.enter_context(store.closed_to_documents(library_id, generation))
            # Admission checks this closure under its generation hold.
            # Catch a claim that won between the early check and closure.
            snapshot: dict[str, float] = {}
            running = active_for_library(library_id, snapshot)
            if running:
                raise KnowledgeLibraryBusy(library_id, running)
            documents = store.library_document_ids(library_id, generation=generation)
            held = store.library_document_ids(library_id, generation=generation, taken_out=True)
        except KnowledgeLibraryGone:
            return _NOT_THIS_LIBRARY | {"documents": 0}
        if held:  # it holds or held a document: the Documents platform is told
            documents, told, still = _unindex_documents(store, library_id, generation, documents, held)
            if not still:  # another library of this id now: none of this delete's to touch
                logger.info("[knowledge] the library was deleted (or made again) while this delete told "
                            "the Documents platform; this delete stops")
                return _NOT_THIS_LIBRARY | {"documents": told}
        # Owed before anything goes: a process that dies part way leaves the
        # rest to the repair pass, never to no one.
        store.owe_removal(library_id, "fetched_pages", generation)
        store.owe_removal(library_id, "crawl_jobs", generation, crawl_jobs=snapshot)
        # Rows, then vectors (owed there), only while this is still the library read.
        deleted = get_knowledge_index().delete_library(library_id, generation=generation)
    removed = clear_fetched_pages(store, library_id)
    if removed:
        store.removal_done(library_id, "fetched_pages", generation)
    else:  # owed again: a repair pass that ran meanwhile may have cleared it
        store.owe_removal(library_id, "fetched_pages", generation)
    crawls = _forget_finished_crawls(store, library_id, snapshot)
    if crawls is not None:
        store.removal_done(library_id, "crawl_jobs", generation)
    pending = [row["copy"] for row in store.removals_owed(library_id)]
    if pending:
        # Named from the copies a delete owes (REMOVAL_COPIES); the line
        # after names the library.
        owed = " and ".join(copy for copy in REMOVAL_COPIES if copy in pending) or "a copy"
        logger.warning("[knowledge] a deleted library's %s could not be removed yet; every repair pass "
                       "tries again", owed)
    logger.info("[knowledge] library %s deleted (%d document(s) unindexed, fetched pages %s, "
                "%s finished crawl(s) removed)", library_id, len(documents),
                "removed" if removed else "NOT removed", "?" if crawls is None else crawls)
    return {"deleted": deleted, "documents": len(documents), "provenance_removed": removed,
            "crawl_jobs_removed": crawls, "complete": not pending, "pending": pending}


#: A delete whose library is not there, or is no longer the one it read:
#: nothing of it is this delete's (the delete that removed it owes the rest).
_NOT_THIS_LIBRARY: dict[str, Any] = {"deleted": False, "provenance_removed": True, "complete": True,
                                     "pending": []}


def finish_owed_removals(index: Any) -> dict[str, Any]:
    """Remove the copies still owed; run by every repair pass after the
    vector backfill. Blocking.

    Each owed copy is removed by the one function that removes it
    (``KnowledgeIndex.clear_vectors``, ``knowledge_ingest.clear_fetched_pages``),
    decided and done under the library's copies lock by what exists at
    that moment under its id: with no library, the whole collection or
    folder goes; with a library -- made again since, or still the one owed
    for (a delete in flight, or one whose process died before its rows
    went), or one whose removed page's copy could not be unlinked -- only
    what that library does not hold goes, so it is never touched. A copy
    is cleared only once that removal is confirmed, and only the debt of
    the generation it was owed for (``removal_done``): a newer delete's,
    recorded meanwhile, stays owed. A delete whose own removal fails after
    a pass cleared its debt owes it again.

    Returns ``{"finished": n, "owed": [{library_id, copy, attempts, error}]}``.
    A copy still owed is a WARNING at its first failed retry (each delete
    already said it), INFO after.
    """
    from kazma_core.stores.knowledge_ingest import clear_fetched_pages

    store = index.store
    out: dict[str, Any] = {"finished": 0, "owed": []}
    for row in store.removals_owed():
        library_id, copy, generation = row["library_id"], row["copy"], row["generation"]
        try:
            if copy == "crawl_jobs":
                # While a delete holds its closure the original library
                # may still exist. A no-op purge then cannot clear the
                # obligation the delete just recorded before removing it.
                if any(item["generation"] == generation for item in store.library_closures(library_id)):
                    out["owed"].append({key: row[key] for key in ("library_id", "copy", "attempts", "error")})
                    continue
                done = _forget_finished_crawls(store, library_id, row.get("crawl_jobs")) is not None
                error = "" if done else "the crawl journal could not remove them yet"
            elif copy == "vectors":
                done = index.clear_vectors(library_id)
                error = "" if done else "the vector store could not remove them yet"
            else:
                done = clear_fetched_pages(store, library_id)
                error = "" if done else "the fetched pages could not be removed yet"
        except (sqlite3.Error, OSError) as exc:  # one copy's failure never stops the others
            done, error = False, f"{type(exc).__name__}: {exc}"
        if done:
            store.removal_done(library_id, copy, generation)
            out["finished"] += 1
            continue
        attempts = store.removal_failed(library_id, copy, generation, error)
        logger.log(logging.WARNING if attempts == 1 else logging.INFO,
                   "[knowledge] %s of library %s still not removed (attempt %d): %s",
                   copy, library_id, attempts, error)
        out["owed"].append({"library_id": library_id, "copy": copy, "attempts": attempts, "error": error})
    if out["finished"]:
        logger.info("[knowledge] %d owed removal(s) of deleted libraries finished", out["finished"])
    return out


def _forget_finished_crawls(store: Any, library_id: str, snapshot: dict[str, float] | None) -> int | None:
    """The library's finished crawls leave the journal (none can resume a
    deleted library) -- never those of a library made again under its id
    meanwhile, read as the journal changes (``crawl_jobs.forget_library``).
    None leaves a durable removal owed until the journal accepts the purge."""
    from kazma_core.config_availability import _storage_failures
    from kazma_core.web_acquire.crawl_jobs import forget_library, library_jobs_remain
    from kazma_core.web_acquire.result import AcquisitionError

    def made_now():
        return store.library_generation(library_id)

    try:
        removed = forget_library(library_id, made_now=made_now, snapshot=snapshot)
        if library_jobs_remain(library_id, snapshot, made_now):
            return None
        return removed
    except (AcquisitionError, *_storage_failures()) as exc:
        logger.warning("[knowledge] library %s deleted, but its finished crawls stay in the "
                       "crawl journal: %s", library_id, type(exc).__name__)
        return None


def _with_records_left(service: Any, library_id: str, documents: list[tuple[str, str]],
                       held: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """*documents* (the library's searchable ones) and every document the
    Documents store (*service*) still records as searchable in the library:
    an unindex that took the chunks out and failed to mark the record (a
    delete that stopped part way, or one on its own) left it, and a library
    made again under the id took the text from it at the next reconcile
    (the eighth re-check). Asked when the library holds or held any
    document's row (*held*, searchable or taken out) -- a record is written
    only while the library holds the chunks, and their rows stay until the
    library goes -- so a library of web pages alone never asks."""
    tenant = held[0][0]  # the library's own space: every row reads it
    known = set(documents)
    left = {(tenant, str(document))
            for document in service.indexed_document_ids(tenant_id=tenant, library_id=library_id)} - known
    if left:
        logger.info("[knowledge] %d document(s) the Documents platform still lists in the library being "
                    "deleted, without searchable chunks, are finished with the delete", len(left))
    return sorted(known | left)


def _unindex_documents(store: Any, library_id: str, generation: str, documents: list[tuple[str, str]],
                       held: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], int, bool]:
    """Unindex from the library, through the Documents platform, *documents*
    and every one it still lists there (:func:`_with_records_left`; *held*:
    every document the library holds a row of); returns them, how many were
    unindexed, and whether the library is still the one the delete read
    (False: the delete stops). Nothing is removed while the Documents
    platform cannot answer (:class:`KnowledgeDocumentsUnavailable`). Each unindex carries *generation* to where it
    writes (``KnowledgeStore.unindex_document`` checks it inside its
    transaction): a check made before a document's lookup was no fence --
    the library deleted and made again while the lookup ran, the document
    indexed into it, lost the new library's chunks (recheck 3, X1). One
    made again keeps the documents indexed into it (its own delete
    unindexes them)."""
    told = 0
    try:
        from kazma_core.documents.ingestion import get_ingestion_service
        from kazma_core.documents.models import DocumentId

        service = get_ingestion_service()
        documents = _with_records_left(service, library_id, documents, held)
        for tenant, document in documents:
            record = service.repository.get_document(tenant_id=tenant, document_id=DocumentId(document))
            if record is None:
                continue  # the documents store no longer knows it: nothing to tell
            service.unindex_document(tenant_id=tenant, actor_id=record.owner_id, document_id=document,
                                     library_id=library_id, library_generation=generation)
            told += 1
            if store.library_generation(library_id) != generation:
                return documents, told, False
    except Exception as exc:
        if store.library_generation(library_id) != generation:
            return documents, told, False  # refused for the library made again: not this delete's to tell
        raise KnowledgeDocumentsUnavailable(
            f"The library holds documents and the Documents platform could not be told: "
            f"{type(exc).__name__}"
        ) from exc
    return documents, told, True
