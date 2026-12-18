"""Tenant-safe adapter between DocumentIR and the existing Knowledge stack."""

from __future__ import annotations

import logging
import threading
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from kazma_core.db.pg_helpers import store_errors
from kazma_core.safety.prompt_fence import format_untrusted_block
from kazma_core.stores.knowledge import (
    KnowledgeLibraryClosing,
    KnowledgeLibraryGone,
    KnowledgeLibraryNotInTenant,
    KnowledgeStorageFull,
    KnowledgeStore,
)
from kazma_core.stores.knowledge_index import (
    KnowledgeHit,
    KnowledgeIndex,
    KnowledgeSearchUnavailable,
    knowledge_index_for,
)

from .config import DocumentConfig
from .indexer import chunk_document_ir, knowledge_chunk_id
from .models import DocumentId, DocumentIR, DocumentResult
from .policy import DocumentPolicy, policy_operation
from .repository import DocumentAccessError, DocumentRepository, IndexRecord, PublicationNotHeld

__all__ = [
    "DocumentIndexResult",
    "DocumentKnowledgeAdapter",
    "DocumentSearchResult",
    "format_document_hits",
]

logger = logging.getLogger(__name__)

#: A document's publications (index, unindex, the restore reconcile) run one
#: at a time per process, by a lock striped on (tenant, document), before the
#: Documents store's hold of the document that every process takes
#: (:meth:`DocumentKnowledgeAdapter.holding`): this lock only keeps a
#: process's own threads from queueing on that one.
_PUBLICATION_LOCKS = tuple(threading.RLock() for _ in range(64))


@dataclass(frozen=True, slots=True)
class _Published:
    """A publication whose record landed inside the document's hold: what
    the rest of it (the vectors, written after the hold) needs."""

    publication: dict[str, Any]
    payload: list[dict[str, Any]]
    previous: list[dict[str, Any]]
    chunk_count: int
    source_url: str


@dataclass(frozen=True, slots=True)
class DocumentIndexResult:
    library_id: str
    chunk_count: int
    published: bool
    source_url: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "library_id": self.library_id,
            "chunk_count": self.chunk_count,
            "published": self.published,
            "source_url": self.source_url,
        }


@dataclass(frozen=True, slots=True)
class DocumentSearchResult:
    hits: tuple[KnowledgeHit, ...]
    prompt_context: str
    #: The layers of the search that should have answered and did not
    #: (``KnowledgeResults.failed``): the hits may miss what they hold.
    failed: tuple[str, ...] = ()

    @property
    def partial(self) -> bool:
        return bool(self.failed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "partial": self.partial,
            "failed": list(self.failed),
            "hits": [
                {
                    "chunk_id": hit.chunk_id,
                    "score": hit.score,
                    "library_id": hit.library_id,
                    "source_url": hit.source_url,
                    "document_id": hit.document_id,
                    "version_id": hit.version_id,
                    "citation_label": hit.citation_label,
                    "content": hit.content,
                    "metadata": hit.metadata,
                }
                for hit in self.hits
            ],
            "prompt_context": self.prompt_context,
        }


def _indexed(document: DocumentIR, library_id: str, published: _Published) -> DocumentResult[DocumentIndexResult]:
    """The answer of a publication that was recorded."""
    data = DocumentIndexResult(
        library_id=library_id,
        chunk_count=published.chunk_count,
        published=bool(published.publication["published"]),
        source_url=published.source_url,
    )
    return DocumentResult(
        ok=True,
        code="document_indexed",
        message="Document version is available in the knowledge library",
        data=data,
        document_id=document.document_id,
        version_id=document.version_id,
    )


def format_document_hits(hits: list[KnowledgeHit] | tuple[KnowledgeHit, ...]) -> str:
    """Format citations and content inside exactly one untrusted-data fence."""
    if not hits:
        return ""
    body = "\n\n".join(
        f"[{hit.citation_label or hit.source_url}]\n{hit.content}" for hit in hits
    )
    return format_untrusted_block(body, source="document_knowledge")


def _library_not_found(document_id: Any = None, version_id: Any = None) -> DocumentResult[Any]:
    """A library this tenant does not hold, said one way (2026-11, FA-234).

    Index answered ``document_access_denied`` and search
    ``library_access_denied`` for the same missing library, and neither said
    it does not exist. Another tenant's library reads exactly like none.
    """
    return DocumentResult(
        ok=False,
        code="library_not_found",
        message="Knowledge library not found",
        document_id=document_id,
        version_id=version_id,
    )

#: Said with every answer of a search part of which could not run, hits or
#: none: an incomplete search never reads as a sure "nothing".
SEARCH_PARTIAL_NOTE = ("Part of this search could not run (a keyword index or meaning search failed), so "
                       "matches may be missing; this is not a complete answer.")


def _search_answer(hits: Any, kept: list[KnowledgeHit], what: str, **ids: Any) -> DocumentResult[Any]:
    """A search's answer: its hits (*kept*, the ones the actor may read) and
    whether it was whole. A partial one says so in its code, its message,
    its warnings and its data (``partial``, ``failed``), with no hits too."""
    failed = tuple(getattr(hits, "failed", ()) or ())
    if failed:
        logger.info("[documents.knowledge] a search answered without %s", ", ".join(failed))
    found = f"Found {len(kept)} {what} chunks"
    return DocumentResult(
        ok=True,
        code=("library" if what == "knowledge" else "document") + ("_search_partial" if failed else "_search_complete"),
        message=f"{found}. {SEARCH_PARTIAL_NOTE}" if failed else found,
        data=DocumentSearchResult(tuple(kept), format_document_hits(kept), failed),
        warnings=(SEARCH_PARTIAL_NOTE,) if failed else (),
        **ids,
    )


def _search_unavailable(exc: KnowledgeSearchUnavailable, document_id: Any = None) -> DocumentResult[Any]:
    """A search no layer could answer: a failure the caller can retry,
    never "found 0"."""
    logger.warning("[documents.knowledge] search could not run: %s", exc)
    return DocumentResult(
        ok=False,
        code="knowledge_search_unavailable",
        message=str(exc),
        document_id=document_id,
        retryable=True,
    )


class DocumentKnowledgeAdapter:
    """Focused publication/search API; no independent embedder or vector store."""

    def __init__(
        self,
        *,
        repository: DocumentRepository,
        knowledge_store: KnowledgeStore,
        knowledge_index: KnowledgeIndex | None = None,
        config: DocumentConfig,
        policy: DocumentPolicy | None = None,
    ) -> None:
        self.repository = repository
        self.store = knowledge_store
        # The store's one index, shared with the Knowledge Library (KB-E12).
        self.index = knowledge_index or knowledge_index_for(knowledge_store)
        self._policy = policy or DocumentPolicy(config)

    @property
    def config(self) -> DocumentConfig:
        return self._policy.current

    def libraries_holding(self, *, tenant_id: str, document_id: Any) -> list[str]:
        """The tenant's libraries a document is searchable in: the document
        store's chunk record and the library's own, since either may hold it.
        The one answer for the Documents page and for delete, which removes
        the document from each."""
        return sorted(
            set(
                self.repository.list_indexed_libraries(
                    tenant_id=tenant_id, document_id=document_id
                )
            )
            | set(
                self.store.list_document_libraries(
                    tenant_id=tenant_id, document_id=str(document_id)
                )
            )
        )

    @staticmethod
    def publication_lock(tenant_id: str, document_id: Any) -> threading.RLock:
        """This process's lock of the document (:data:`_PUBLICATION_LOCKS`)."""
        key = f"{tenant_id}\x1f{document_id}".encode()
        return _PUBLICATION_LOCKS[zlib.crc32(key) % len(_PUBLICATION_LOCKS)]

    @property
    def _hold_state(self) -> threading.local:
        """This thread's holds of this adapter: how deep, and what waits for
        the outermost to end (:meth:`when_free`)."""
        state = vars(self).get("_hold_threads")
        if state is None:
            state = vars(self).setdefault("_hold_threads", threading.local())
        return state

    def when_free(self, work: Any) -> None:
        """Run *work* -- vectors to write or retire, which can load the
        embedder and read settings -- once this thread holds no document
        (after the outermost hold committed; at once when none is open): a
        hold reads and writes nothing else, and is held no longer than its
        decision. Best effort, as every vector write: it says its own
        failures."""
        state = self._hold_state
        if getattr(state, "depth", 0):
            state.after.append(work)
        else:
            work()

    @contextmanager
    def holding(self, tenant_id: str, document_id: Any) -> Iterator[None]:
        """Hold the document for one decision that changes either store
        about it -- a publication and its record, an undo, an unindex and
        its mark, a reconcile's repair, a delete -- across processes: this
        process's lock, then the Documents store's hold
        (``DocumentRepository.holding_document_index``: SQLite's write lock,
        Postgres's advisory lock of the document), which every process's
        record, mark and repair waits for. Inside it, the decision reads
        what both stores hold now and acts only on that; a hold already open
        on this thread is joined (the ninth re-check: the lock was this
        process's alone, and another process's repair acted on reads taken
        before a removal)."""
        state = self._hold_state
        outermost = not getattr(state, "depth", 0)
        with self.publication_lock(tenant_id, document_id):
            if outermost:
                state.after = []
            state.depth = getattr(state, "depth", 0) + 1
            try:
                with self.repository.holding_document_index(tenant_id=tenant_id,
                                                            document_id=DocumentId(document_id)):
                    yield
            finally:
                state.depth -= 1
                if outermost:
                    # What waited for the hold runs now that it is free --
                    # also when it rolled back: each piece is a vector write
                    # or removal that checks the library itself.
                    after, state.after = state.after, []
                    for work in after:
                        work()

    @policy_operation
    def index_document_ir(
        self,
        document: DocumentIR,
        *,
        tenant_id: str,
        actor_id: str,
        library_id: str,
    ) -> DocumentResult[DocumentIndexResult]:
        with self.publication_lock(tenant_id, document.document_id):
            return self._index_document_ir(
                document, tenant_id=tenant_id, actor_id=actor_id, library_id=library_id
            )

    def _index_document_ir(
        self,
        document: DocumentIR,
        *,
        tenant_id: str,
        actor_id: str,
        library_id: str,
    ) -> DocumentResult[DocumentIndexResult]:
        undone: list[dict[str, Any]] = []
        try:
            if self.store.get_library_for_tenant(library_id, tenant_id) is None:
                # Nothing to chunk for; a library there now is asked again inside the hold.
                return _library_not_found(document.document_id, document.version_id)
            chunks = list(chunk_document_ir(document, self.config))  # no store read: before the hold
            # The space's Knowledge limit is a setting: read before the hold,
            # which reads no other store (a second checkout of a held space
            # is refused once Spaces' second lock is armed).
            share = self.store.space_share(tenant_id)
            nested = bool(getattr(self._hold_state, "depth", 0))
            #: The publication written into the library, and what it replaced:
            #: undone if the hold does not commit its record.
            pending: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
            committed = False
            try:
                with self.holding(tenant_id, document.document_id):
                    answer = self._publish_held(document, chunks, tenant_id=tenant_id, actor_id=actor_id,
                                                library_id=library_id, pending=pending, share=share)
                committed = True
            finally:
                if pending and not committed:
                    # Its record failed -- a statement, the library's answer,
                    # the hold's COMMIT -- and the hold rolled back: the
                    # publication is undone under the hold again, by what the
                    # Documents store records then (never what the failed
                    # transaction saw), where it is still the library's.
                    self._withdraw_again(document, tenant_id=tenant_id, library_id=library_id,
                                         publication=pending[0][0], previous=pending[0][1], undone=undone)
                for withdrawn in undone:
                    self.when_free(lambda withdrawn=withdrawn: self._settle_withdrawn(document, library_id, withdrawn))
            if isinstance(answer, DocumentResult):
                return answer
            if nested:
                # Inside a hold of the caller's (the index reconcile's): the
                # record lands when that hold commits, the vectors after it.
                self.when_free(lambda: self._vectors_then_answer(document, library_id, answer))
                return _indexed(document, library_id, answer)
            return self._vectors_then_answer(document, library_id, answer)
        except KnowledgeLibraryClosing:
            # A delete of the library has read the documents it takes out:
            # refused before anything was written, as the library about to
            # be gone (KnowledgeStore.closed_to_documents).
            logger.info("[documents.knowledge] document %s not indexed into %s: the library is being "
                        "deleted", document.document_id, library_id)
            return _library_not_found(document.document_id, document.version_id)
        except KnowledgeLibraryNotInTenant:
            # Deleted after the check above and before its write -- it read
            # as access denied (the eighth re-check's interleaved sessions):
            # nothing was written.
            logger.info("[documents.knowledge] document %s not indexed into %s: the library was deleted "
                        "before it was written", document.document_id, library_id)
            return _library_not_found(document.document_id, document.version_id)
        except KnowledgeLibraryGone:
            # Any other way the library went -- deleted, or deleted and made
            # again, under a step that writes for the one it read (the ninth
            # re-check: deleted before the vectors, it read as a failure to
            # retry): the library is gone, said so.
            logger.info("[documents.knowledge] document %s not indexed into %s: the library was deleted "
                        "while it was published", document.document_id, library_id)
            return _library_not_found(document.document_id, document.version_id)
        except (DocumentAccessError, PermissionError) as exc:
            return DocumentResult(
                ok=False,
                code="document_access_denied",
                message=str(exc),
                document_id=document.document_id,
                version_id=document.version_id,
            )
        except KnowledgeStorageFull as exc:
            # The Knowledge Library's own admission (its quota, or the
            # space's share): refused before anything was written, in
            # Kazma's words; freeing room in the space lets a retry through.
            logger.info("[documents.knowledge] document %s not indexed into %s: %s",
                        document.document_id, library_id, exc)
            return DocumentResult(
                ok=False,
                code="knowledge_storage_full",
                message=str(exc),
                document_id=document.document_id,
                version_id=document.version_id,
            )
        except Exception:
            logger.warning(
                "[documents.knowledge] Document index failed tenant=%s library=%s "
                "document=%s version=%s",
                tenant_id,
                library_id,
                document.document_id,
                document.version_id,
                exc_info=True,
            )
            return DocumentResult(
                ok=False,
                code="document_index_failed",
                message="Document indexing failed safely and can be retried",
                document_id=document.document_id,
                version_id=document.version_id,
                retryable=True,
            )

    def _publish_held(self, document: DocumentIR, chunks: list[Any], *, tenant_id: str, actor_id: str,
                      library_id: str, pending: list[Any], share: int | None) -> DocumentResult[Any] | _Published:
        """Inside the document's hold: the publication and its record, both
        decided on what the stores hold now. The publication takes the next
        place in the document's order (``next_index_sequence``, past
        everything either store holds for it); the record is written only
        while the library holds every chunk under the very publication it
        names, read in the record's own transaction. Once the library holds
        the publication it is in *pending*: a record that fails any other
        way raises, and the caller undoes it once the hold has rolled back."""
        record = self.repository.get_document(
            tenant_id=tenant_id,
            document_id=document.document_id,
            actor_id=actor_id,
        )
        version = self.repository.get_version(
            tenant_id=tenant_id,
            version_id=document.version_id,
            actor_id=actor_id,
        )
        if record is None or version is None or version.document_id != document.document_id:
            raise DocumentAccessError("document version is unavailable")
        # Publishing changes what every user of the library can find:
        # write access, not read (audit 2026-10-26 AUD-061).
        if not self.repository.has_access(
            tenant_id=tenant_id, document_id=document.document_id,
            actor_id=actor_id, permission="write",
        ):
            raise DocumentAccessError("indexing a document needs write access")
        if record.current_version_id != document.version_id:
            raise ValueError("only the document's current immutable version may be activated")
        held = self.store.document_state(tenant_id=tenant_id, library_id=library_id,
                                         document_id=str(document.document_id))
        if held.generation is None:
            return _library_not_found(document.document_id, document.version_id)
        if not chunks:
            raise ValueError("DocumentIR produced no indexable structural chunks")
        if any(chunk.source_sha256 != version.source_sha256 for chunk in chunks):
            raise ValueError("DocumentIR source hash does not match the immutable version")
        payload = [
            chunk.to_knowledge_dict(library_id=library_id, title=record.title)
            for chunk in chunks
        ]
        previous = self.store.get_document_chunks(
            tenant_id=tenant_id,
            library_id=library_id,
            document_id=str(document.document_id),
        )
        sequence = self.repository.next_index_sequence(tenant_id=tenant_id, document_id=document.document_id,
                                                       floor=held.top)
        # A restored library may hold identical text from before a later
        # add or removal. Only reuse a publication at least as recent as
        # this library's record, including when explicitly adding it back.
        recorded = self.repository.list_document_chunks(
            tenant_id=tenant_id, library_id=library_id, document_id=document.document_id, include_inactive=True,
        )
        publication = self.index.publish_document_version(
            tenant_id=tenant_id,
            library_id=library_id,
            document_id=str(document.document_id),
            version_id=str(document.version_id),
            source_sha256=version.source_sha256,
            chunks=payload,
            sequence=sequence,
            minimum_sequence=max((row.index_sequence for row in recorded), default=0),
            generation=held.generation,
            vectors=False,
            space_share=share,
        )
        pending.append((publication, previous))
        generation = str(publication["generation"])
        token = str(publication.get("publication") or "")
        try:
            # Recorded only while the library made at *generation* still
            # holds every chunk under this very publication, asked inside
            # the record's transaction: a delete that took them out leaves
            # no record behind (the sixth re-check), and a record never
            # names a publication the library no longer holds (the ninth).
            # The record names the publication and its order: an unindex is
            # finished, an undo decides and a reconcile orders by them.
            self.repository.record_indexed_version(
                tenant_id=tenant_id,
                library_id=library_id,
                document_id=document.document_id,
                version_id=document.version_id,
                chunks=chunks,
                still_published=lambda ids: self._searchable_now(library_id, ids, generation=generation,
                                                                 publication=token),
                publication=token,
                index_sequence=int(publication.get("sequence") or 0),
            )
        except PublicationNotHeld:
            # Nothing to put back: what the record was for is gone already.
            pending.clear()
            return self._not_recorded(document, library_id, generation)
        return _Published(publication=publication, payload=payload, previous=previous,
                          chunk_count=len(chunks), source_url=chunks[0].source_url)

    def _vectors_then_answer(self, document: DocumentIR, library_id: str,
                             published: _Published) -> DocumentResult[DocumentIndexResult]:
        """After the hold: the publication's meaning vectors (embedding
        holds no store), then the answer. A library deleted since the record
        (its delete unindexed the document once the hold was free) is said
        as gone; the vectors are otherwise best effort, as every
        publication's (the repair sweep embeds what is missing)."""
        publication = published.publication
        try:
            self.index.write_published_vectors(library_id, str(document.document_id), str(document.version_id),
                                               published.payload, publication)
        except KnowledgeLibraryGone:
            if self.store.library_generation(library_id) != str(publication["generation"]):
                logger.info("[documents.knowledge] document %s: library %s was deleted after its record was "
                            "written", document.document_id, library_id)
                return _library_not_found(document.document_id, document.version_id)
            logger.warning("[documents.knowledge] the vectors of document %s were not written; the repair "
                           "sweep embeds them", document.document_id, exc_info=True)
        return _indexed(document, library_id, published)

    def _withdraw_again(self, document: DocumentIR, *, tenant_id: str, library_id: str,
                        publication: dict[str, Any], previous: list[dict[str, Any]],
                        undone: list[dict[str, Any]]) -> None:
        """A publication whose record did not commit: undone under the
        document's hold (taken again, or joined when an outer one is open --
        then what it decides by is what that hold commits), by what the
        Documents store records (:meth:`_withdraw`)."""
        try:
            with self.holding(tenant_id, document.document_id):
                withdrawn = self._withdraw(document, tenant_id=tenant_id, library_id=library_id,
                                           publication=publication, previous=previous)
        except store_errors():
            logger.critical(
                "[documents.knowledge] a publication whose record did not commit could not be undone "
                "tenant=%s library=%s document=%s; the index reconcile compares the library with the "
                "documents store at the next start", tenant_id, library_id, document.document_id, exc_info=True)
            return
        if withdrawn:
            undone.append(withdrawn)

    def unindex_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        library_id: str,
        document_id: Any,
        library_generation: str | None = None,
    ) -> DocumentResult[dict[str, Any]]:
        """Take the document out of the library. *library_generation*
        (``KnowledgeStore.library_generation``), when given, is the library
        the caller read -- a library delete -- and the unindex acts only
        while it is still the library of the id, checked where it writes:
        one made again meanwhile, the document indexed into it, keeps it
        (``library_not_found``, nothing written; recheck 3, X1). The
        documents store's record of the chunks goes with the chunks: never
        for a publication the library holds searchable when it is written
        (recheck 4, X1). Both writes are made inside the document's hold
        (:meth:`holding`), the unindex with its place in the document's
        order: the evidence a reconcile orders a restored store by."""
        with self.holding(tenant_id, document_id):
            return self._unindex_document(
                tenant_id=tenant_id, actor_id=actor_id, library_id=library_id,
                document_id=document_id, library_generation=library_generation,
            )

    def _unindex_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        library_id: str,
        document_id: Any,
        library_generation: str | None = None,
    ) -> DocumentResult[dict[str, Any]]:
        record = self.repository.get_document(
            tenant_id=tenant_id,
            document_id=document_id,
            actor_id=actor_id,
        )
        if record is None:
            return DocumentResult(
                ok=False,
                code="document_access_denied",
                message="Document is unavailable",
                document_id=document_id,
            )
        if self.store.get_library_for_tenant(library_id, tenant_id) is None:
            return _library_not_found(document_id)
        # Taking a document out of a library is a change to it: write access,
        # not read (audit 2026-10-26 AUD-061).
        if not self.repository.has_access(
            tenant_id=tenant_id, document_id=record.id, actor_id=actor_id,
            permission="write",
        ):
            return DocumentResult(
                ok=False,
                code="document_access_denied",
                message="Removing a document from a library needs write access",
                document_id=document_id,
            )
        held = self.store.document_state(tenant_id=tenant_id, library_id=library_id, document_id=str(record.id))
        sequence = self.repository.next_index_sequence(tenant_id=tenant_id, document_id=record.id, floor=held.top)
        taken: list[str] = []
        try:
            count = self.index.unindex_document(
                tenant_id=tenant_id,
                library_id=library_id,
                document_id=str(record.id),
                generation=library_generation,
                sequence=sequence,
                later=taken,
            )
            self.when_free(lambda: self.index.retire_vectors(library_id, taken, f"unindexed document {record.id}"))
        except KnowledgeLibraryGone:
            # Not the library the caller read: its record of the document's
            # chunks stays too.
            return _library_not_found(document_id)
        # The record goes as the chunks went: every row of the document in
        # the library except one whose chunk the library holds searchable
        # when the record is written, asked in the transaction that writes
        # it. A publication made since the write above -- the lock is
        # reentrant, and the library may have been made again under its id
        # with the document indexed into it -- keeps its record as the
        # library keeps its chunks (recheck 4, X1). A mark that fails leaves
        # the record and the library's tombstones, which carry the
        # unindex's order: the index reconcile finishes it (finish_unindex),
        # never publishing the text again.
        self._mark_unindexed(tenant_id, record.id, library_id, sequence=sequence)
        return DocumentResult(
            ok=True,
            code="document_unindexed",
            message="Document chunks were removed from active retrieval",
            data={"library_id": library_id, "chunk_count": count},
            document_id=record.id,
        )

    def _mark_unindexed(self, tenant_id: str, document_id: Any, library_id: str, *, sequence: int = 0) -> int:
        """The Documents store's record of the document in the library goes
        as its chunks went: every row except one whose chunk the library
        holds searchable when the mark is written, asked in its transaction;
        the rows marked keep the unindex's order (*sequence*)."""
        return self.repository.tombstone_document_chunks(
            tenant_id=tenant_id,
            document_id=document_id,
            library_id=library_id,
            still_searchable=lambda ids: self._searchable_now(library_id, ids),
            index_sequence=sequence,
        )

    def finish_unindex(self, *, tenant_id: str, library_id: str, document_id: Any, sequence: int = 0) -> int:
        """Finish an unindex whose Knowledge write landed and whose Documents
        mark did not (it failed): the index reconcile calls it, inside the
        document's hold, when the library's latest unindex of the document
        (its order, *sequence*) came after the publication the record names,
        where it used to publish the removed text again. Marks as
        :meth:`unindex_document` does, under the document's hold; returns
        the rows marked."""
        with self.holding(tenant_id, document_id):
            return self._mark_unindexed(tenant_id, document_id, library_id, sequence=sequence)

    def _searchable_now(self, library_id: str, chunk_ids: list[str], *,
                        generation: str | None = None, publication: str | None = None) -> set[str]:
        """Which of the documents store's *chunk_ids* the library holds
        searchable now: whichever library of the id it is, or with
        *generation* only the library made then (none of them otherwise);
        with *publication* only under that publication."""
        held = self.store.held_chunk_ids(
            library_id, [knowledge_chunk_id(library_id, chunk) for chunk in chunk_ids],
            generation=generation, publication=publication)
        return {chunk for chunk in chunk_ids if knowledge_chunk_id(library_id, chunk) in held}

    def _withdraw(self, document: DocumentIR, *, tenant_id: str, library_id: str,
                  publication: dict[str, Any], previous: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Undo a publication whose record failed (any failure but
        :class:`PublicationNotHeld`): the library is left holding for the
        document what the Documents store records, or nothing.

        The undo used to put back the cached *previous* version, or take
        the document out by its id, whatever happened meanwhile (the seventh
        re-check, Part 1); then it decided by version ids, and a version
        published again with other chunk sizes kept the new chunks under a
        record of the old ones (the eighth re-check). Now:

        - a publication that wrote nothing (the version was held already)
          has nothing to undo;
        - the decision is made while the document's Documents record is
          held (``while_index_record_held``: no record or mark of it lands
          meanwhile), from what it records there -- the chunk ids and the
          publication that names them (:class:`IndexRecord`): a record of
          this very publication (another writer's replay of it, or a commit
          whose answer was lost) stands; *previous* is put back only when
          its chunks are exactly the recorded ones, under the publication
          the record names -- never a version still provisional, never other
          chunks of the same version; with nothing recorded every row of the
          document goes, and with anything else recorded only this
          publication's rows (the index reconcile puts back what is
          recorded);
        - Knowledge acts in one transaction only while the library is the
          one published into and every searchable row of the document is
          this publication's (its token,
          ``KnowledgeStore.withdraw_document_publication``): a newer
          publication, even of the same version, is never touched.

        An undo that cannot run is said (CRITICAL) and nothing is restored
        or removed blindly: the index reconcile compares the library with
        the Documents store at the next start. Run inside the document's
        hold; returns what was withdrawn (its vectors are settled by the
        caller once the hold is free, :meth:`_settle_withdrawn`), or None."""
        token = str(publication.get("publication") or "")
        if not publication.get("published") or not token:
            logger.info("[documents.knowledge] document %s: the failed publication into %s wrote nothing; "
                        "nothing to undo", document.document_id, library_id)
            return None
        before = frozenset(str(row["id"]) for row in previous)

        def decide(recorded: IndexRecord) -> dict[str, Any] | None:
            if token in recorded.publications:
                return None  # this publication is what is recorded: it stands
            held = frozenset(knowledge_chunk_id(library_id, chunk) for chunk in recorded.chunk_ids)
            # Put back only the very chunks recorded, under the publication
            # that names them: a record names one (or none, before they were).
            restore = previous if previous and held and held == before else None
            named = sorted(recorded.publications)
            return self.store.withdraw_document_publication(
                tenant_id=tenant_id, library_id=library_id, document_id=str(document.document_id),
                generation=str(publication["generation"]), publication=token,
                restore=restore, whole_document=not held,
                restore_publication=named[0] if len(named) == 1 else "",
                restore_sequence=recorded.sequence)

        try:
            withdrawn = self.repository.while_index_record_held(
                tenant_id=tenant_id, library_id=library_id, document_id=document.document_id, act=decide)
        except Exception:
            logger.critical(
                "[documents.knowledge] a failed publication could not be undone tenant=%s library=%s "
                "document=%s; nothing was put back or removed blindly, and the index reconcile compares "
                "the library with the documents store at the next start",
                tenant_id, library_id, document.document_id, exc_info=True,
            )
            return None
        if not withdrawn or not withdrawn["withdrawn"]:
            logger.info("[documents.knowledge] document %s: the failed publication into %s is no longer what "
                        "the library holds (recorded, replaced, taken out or the library made again); "
                        "nothing undone", document.document_id, library_id)
            return None
        return withdrawn

    def _settle_withdrawn(self, document: DocumentIR, library_id: str, withdrawn: dict[str, Any]) -> None:
        """The vectors of an undone publication, after the hold: best effort."""
        try:
            self.index.settle_withdrawn_vectors(library_id, str(document.document_id), withdrawn)
        except Exception:
            logger.warning("[documents.knowledge] the vectors of a withdrawn publication of %s stay until the "
                           "repair sweep", document.document_id, exc_info=True)

    def _not_recorded(self, document: DocumentIR, library_id: str,
                      generation: str) -> DocumentResult[DocumentIndexResult]:
        """The answer for a publication whose record was refused
        (:class:`PublicationNotHeld`): the library deleted, made again or
        being deleted reads as gone; a library that stays had the document
        taken out meanwhile (another unindex), a failure a retry can fix."""
        closing = any(row["generation"] == generation for row in self.store.library_closures(library_id))
        if closing or self.store.library_generation(library_id) != generation:
            logger.info("[documents.knowledge] document %s not recorded in %s: the library was deleted "
                        "after its chunks were written", document.document_id, library_id)
            return _library_not_found(document.document_id, document.version_id)
        logger.info("[documents.knowledge] document %s not recorded in %s: it was taken out of the "
                    "library after its chunks were written", document.document_id, library_id)
        return DocumentResult(
            ok=False,
            code="document_index_failed",
            message="Document indexing failed safely and can be retried",
            document_id=document.document_id,
            version_id=document.version_id,
            retryable=True,
        )

    async def search_document(
        self,
        query: str,
        *,
        tenant_id: str,
        actor_id: str,
        library_id: str,
        document_id: Any,
        top_k: int = 5,
    ) -> DocumentResult[DocumentSearchResult]:
        record = self.repository.get_document(
            tenant_id=tenant_id,
            document_id=document_id,
            actor_id=actor_id,
        )
        if record is None:
            return DocumentResult(
                ok=False,
                code="document_access_denied",
                message="Document is unavailable",
                document_id=document_id,
            )
        if self.store.get_library_for_tenant(library_id, tenant_id) is None:
            return _library_not_found(document_id)
        try:
            hits = await self.index.search_document(
                query,
                tenant_id=tenant_id,
                library_id=library_id,
                document_id=str(record.id),
                top_k=top_k,
            )
        except KnowledgeSearchUnavailable as exc:
            return _search_unavailable(exc, record.id)
        return _search_answer(hits, list(hits), "document", document_id=record.id,
                              version_id=record.current_version_id)

    async def search_library(
        self,
        query: str,
        *,
        tenant_id: str,
        library_id: str,
        top_k: int = 5,
        actor_id: str | None = None,
    ) -> DocumentResult[DocumentSearchResult]:
        if self.store.get_library_for_tenant(library_id, tenant_id) is None:
            return _library_not_found()
        try:
            hits = await self.index.search(
                query, library_id, top_k=top_k, tenant_id=tenant_id
            )
        except KnowledgeSearchUnavailable as exc:
            return _search_unavailable(exc)
        kept = list(hits)
        if actor_id:
            # Enforce per-document read ACL on library-wide search (mirror
            # search_document's get_document(actor_id=...) gate). Previously an
            # actor denied read on a document could still retrieve its chunk
            # text through any library it can query (audit finding).
            kept = [
                h for h in kept
                if not h.document_id
                or self.repository.has_access(
                    tenant_id=tenant_id,
                    document_id=h.document_id,
                    actor_id=actor_id,
                    permission="read",
                )
            ]
        return _search_answer(hits, kept, "knowledge")
