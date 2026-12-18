"""Tenant-safe adapter between DocumentIR and the existing Knowledge stack."""

from __future__ import annotations

import logging
import threading
import zlib
from dataclasses import dataclass
from typing import Any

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
from .models import DocumentIR, DocumentResult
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
#: at a time per process, by a lock striped on (tenant, document): the
#: reconcile re-publishes what the documents store records as searchable, and
#: must never land between an unindex's two writes and undo it.
_PUBLICATION_LOCKS = tuple(threading.RLock() for _ in range(64))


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
        """The lock every publication of this document holds."""
        key = f"{tenant_id}\x1f{document_id}".encode()
        return _PUBLICATION_LOCKS[zlib.crc32(key) % len(_PUBLICATION_LOCKS)]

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
        try:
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
            if self.store.get_library_for_tenant(library_id, tenant_id) is None:
                return _library_not_found(document.document_id, document.version_id)
            chunks = list(chunk_document_ir(document, self.config))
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
            publication = self.index.publish_document_version(
                tenant_id=tenant_id,
                library_id=library_id,
                document_id=str(document.document_id),
                version_id=str(document.version_id),
                source_sha256=version.source_sha256,
                chunks=payload,
            )
            generation = str(publication["generation"])
            try:
                # Recorded only while the library made at *generation* still
                # holds every chunk, asked inside the record's transaction: a
                # delete (another process's) that took them out after they
                # were written leaves no record behind (the sixth re-check).
                # The record names the publication the library holds them
                # under: an unindex is finished, and an undo decides, by it.
                self.repository.record_indexed_version(
                    tenant_id=tenant_id,
                    library_id=library_id,
                    document_id=document.document_id,
                    version_id=document.version_id,
                    chunks=chunks,
                    still_published=lambda ids: self._searchable_now(library_id, ids, generation=generation),
                    publication=str(publication.get("publication") or ""),
                )
            except PublicationNotHeld:
                # Nothing to put back: what the record was for is gone already.
                return self._not_recorded(document, library_id, generation)
            except Exception:
                # Any other failure -- a statement, the library's answer,
                # the COMMIT -- recorded nothing: the publication is undone
                # where it is still the library's, by what the Documents
                # store records (never blindly), then the failure is said.
                self._withdraw(document, tenant_id=tenant_id, library_id=library_id,
                               publication=publication, previous=previous)
                raise
            data = DocumentIndexResult(
                library_id=library_id,
                chunk_count=len(chunks),
                published=bool(publication["published"]),
                source_url=chunks[0].source_url,
            )
            return DocumentResult(
                ok=True,
                code="document_indexed",
                message="Document version is available in the knowledge library",
                data=data,
                document_id=document.document_id,
                version_id=document.version_id,
            )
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
        (recheck 4, X1)."""
        with self.publication_lock(tenant_id, document_id):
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
        try:
            count = self.index.unindex_document(
                tenant_id=tenant_id,
                library_id=library_id,
                document_id=str(record.id),
                generation=library_generation,
            )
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
        # the record and the library's tombstones: the index reconcile
        # finishes it (finish_unindex), never publishing the text again.
        self._mark_unindexed(tenant_id, record.id, library_id)
        return DocumentResult(
            ok=True,
            code="document_unindexed",
            message="Document chunks were removed from active retrieval",
            data={"library_id": library_id, "chunk_count": count},
            document_id=record.id,
        )

    def _mark_unindexed(self, tenant_id: str, document_id: Any, library_id: str) -> int:
        """The Documents store's record of the document in the library goes
        as its chunks went: every row except one whose chunk the library
        holds searchable when the mark is written, asked in its transaction."""
        return self.repository.tombstone_document_chunks(
            tenant_id=tenant_id,
            document_id=document_id,
            library_id=library_id,
            still_searchable=lambda ids: self._searchable_now(library_id, ids),
        )

    def finish_unindex(self, *, tenant_id: str, library_id: str, document_id: Any) -> int:
        """Finish an unindex whose Knowledge write landed and whose Documents
        mark did not (it failed): the index reconcile calls it for a version
        the library holds only as taken out
        (``KnowledgeStore.document_taken_out``), where it used to publish the
        removed text again. Marks as :meth:`unindex_document` does, under the
        document's publication lock; returns the rows marked."""
        with self.publication_lock(tenant_id, document_id):
            return self._mark_unindexed(tenant_id, document_id, library_id)

    def _searchable_now(self, library_id: str, chunk_ids: list[str], *,
                        generation: str | None = None) -> set[str]:
        """Which of the documents store's *chunk_ids* the library holds
        searchable now: whichever library of the id it is, or with
        *generation* only the library made then (none of them otherwise)."""
        held = self.store.held_chunk_ids(
            library_id, [knowledge_chunk_id(library_id, chunk) for chunk in chunk_ids],
            generation=generation)
        return {chunk for chunk in chunk_ids if knowledge_chunk_id(library_id, chunk) in held}

    def _withdraw(self, document: DocumentIR, *, tenant_id: str, library_id: str,
                  publication: dict[str, Any], previous: list[dict[str, Any]]) -> None:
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
        the Documents store at the next start."""
        token = str(publication.get("publication") or "")
        if not publication.get("published") or not token:
            logger.info("[documents.knowledge] document %s: the failed publication into %s wrote nothing; "
                        "nothing to undo", document.document_id, library_id)
            return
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
                restore_publication=named[0] if len(named) == 1 else "")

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
            return
        if not withdrawn or not withdrawn["withdrawn"]:
            logger.info("[documents.knowledge] document %s: the failed publication into %s is no longer what "
                        "the library holds (recorded, replaced, taken out or the library made again); "
                        "nothing undone", document.document_id, library_id)
            return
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
