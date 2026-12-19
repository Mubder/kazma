"""Knowledge Index — per-library vector + lexical retrieval with RRF.

This module is the **retrieval engine** for Knowledge Libraries.  It is
deliberately decoupled from chat memory:

- Each library gets its own ChromaDB collection ``kazma_kb_<library_id>``,
  separate from anything chat memory uses. Knowledge is injected into a
  turn as fenced, untrusted data; it is never written into memory.
- We reuse the :class:`~kazma_core.memory.vector_store_global.VectorStore`
  class and the shared embedder singleton, so embeddings stay consistent
  with the rest of the system and the model is never loaded twice.

Retrieval gathers two layers and judges what they found:

    query  ─► ChromaDB cosine  ─┐
           ─► FTS5 BM25 (lib)  ─┤
                                 ├─► RRF (k=60) ─► join SQLite ─► judged on evidence ─► KnowledgeHit[]

The :class:`~kazma_core.stores.knowledge.KnowledgeStore` (SQLite) is the
source of truth for full content; ChromaDB holds the vector, the tag of
the embedder that made it and the library and document ids -- no text
(KB-Q01) -- and FTS5 holds a tokenized copy.  At retrieval time the RRF
blender gathers the candidates, we join back to SQLite for the full content
and provenance, and :func:`_judge` keeps only those about the question,
best first (KQ01: the fusion always had something to show).  Retrieval
still works (via FTS5) when ChromaDB is unavailable.

Vectors carry the identity of the embedder that MADE them
(:func:`~kazma_core.memory.vector_store_global.embedder_identity`, read off
the embedder instance -- Knowledge audit KB-E03). Searches read only vectors
of the active identity, and the repair sweep re-makes every other one; a
library's coverage is the share of its chunks whose vector carries the
active identity, recorded by the sweep and read by the page without opening
the vector store.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import threading
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazma_core.memory import chroma_local
from kazma_core.memory.vector_store_global import (
    VectorSearchFailed,
    VectorStore,
    compact_vectors,
    index_reloads,
    release_dropped_vectors,
    reload_vector_indexes,
)
from kazma_core.paths import vector_memory_path
from kazma_core.stores.knowledge import (
    CopiesMoved,
    KnowledgeKeywordSearchFailed,
    KnowledgeLibraryGone,
    KnowledgeStore,
    decided_again,
    get_knowledge_store,
)

__all__ = [
    "KnowledgeHit",
    "KnowledgeIndex",
    "KnowledgeInject",
    "KnowledgePublishError",
    "KnowledgeResults",
    "KnowledgeSearchUnavailable",
    "build_knowledge_inject",
    "drop_knowledge_index",
    "get_knowledge_index",
    "kb_auto_inject_enabled",
    "kb_smart_search_enabled",
    "knowledge_index_for",
    "digest_problems",
    "repair_metric_lines",
    "reset_knowledge_index",
    "run_repair_sweep",
    "vector_readiness",
]

logger = logging.getLogger(__name__)

# Reciprocal Rank Fusion smoothing constant.  Matches ``adapter.py`` so the
# fusion math is identical to the proven 4-layer memory blender.
_RRF_K = 60

#: Results a caller may ask for at once (KB-S13: the route and the agent's
#: tool passed any number through; every layer then fetched four times it).
MAX_TOP_K = 20

# ── Relevance: what a library search shows (KQ01) ──────────────────────────
#
# The fusion ranks by position, so it always had something to show: on the
# retrieval benchmark (``stores/knowledge_benchmark.py``) the tool returned
# five hits and the auto-inject three for every question nothing in the
# libraries answers (abstention 0.00, both paths, both languages). A
# candidate is shown only on EVIDENCE, the rule memory's recall uses
# (``memory/recall.py`` ``_rank_by_evidence``): its meaning similarity ABOVE
# the question's background -- what unrelated chunks reach for it, the mean
# of meaning ranks 4-15 -- plus the share of the question's content words it
# holds (``memory/query_terms``: English and Arabic stopwords out, Arabic
# folded). Below the floor nothing is shown; behind the best by more than
# the gap, nothing either. The order is the evidence too: the fusion gave
# every library's best chunk the same score, so a near miss in another
# library tied with the answer (benchmark MRR 0.80 by fusion, 0.95 by
# evidence, both with no floor). With no vector to judge by, the words
# decide alone: at least half the question (memory's words-only rule).
#
# The values come from a sweep on the benchmark's tuning questions (floor
# 0.04-0.12, gap 0.10-0.20 and none, coverage weight 0.08-0.20, coverage by
# rarity or not), bge-m3 vectors replayed. The floor is the knee: at 0.06
# abstention is 0.14, at 0.08 it is 0.50 for one answer in twenty (a
# paraphrase, a Gulf-Arabic wording and a cross-language question whose
# answer is barely above the background), at 0.10 it is 0.57 for one in ten.
# The questions it cannot refuse ask about a neighbour of what the library
# holds (Orbit's own encryption keys beside its key pairs, a plan's price
# beside its rate limit): a higher floor loses answers before it finds
# those. The gap lifts precision from 0.22 to 0.57 (the floor takes it to
# 0.71) and keeps two-part answers whole, which 0.10 did not. Coverage
# weighted by rarity scored lower.
#
# Words alone (no vector store, or no vector made yet) cannot tell a
# paraphrase from a neighbour. Half the question, memory's rule, finds 31 of
# the 58 answers and refuses 11 of the 14 questions nothing answers (held
# out: 6 of 12 and 4 of 4); a third of it finds 40 and refuses 9 (held out:
# 7 and 2). The fusion with no rule found 46 and refused none.

#: Candidates read from each layer of each library: this many per hit asked.
_CANDIDATES_PER_HIT = 4
_BACKGROUND_RANKS = (3, 15)
#: bge-m3's level for unrelated documentation chunks on the benchmark (the
#: median background, 0.45), used while fewer than five background ranks
#: exist: a small library.
_BACKGROUND_PRIOR = 0.45
_BACKGROUND_MIN_SAMPLES = 5
_COVERAGE_WEIGHT = 0.12
_EVIDENCE_FLOOR = 0.08
#: Below it a hit is shown as possibly related.
_EVIDENCE_STRONG = 0.15
_EVIDENCE_GAP = 0.15
_WORDS_ONLY_FLOOR = 0.5
_WORDS_ONLY_GAP = 0.34


def _question_background(dense: list[float]) -> float:
    """What chunks unrelated to the question reach for it by meaning: the
    mean of meaning ranks 4-15, blended with :data:`_BACKGROUND_PRIOR` while
    fewer than :data:`_BACKGROUND_MIN_SAMPLES` of those ranks exist."""
    ordered = sorted((float(x) for x in dense), reverse=True)
    lo, hi = _BACKGROUND_RANKS
    window = ordered[lo:hi]
    missing = max(0, _BACKGROUND_MIN_SAMPLES - len(window))
    return (sum(window) + _BACKGROUND_PRIOR * missing) / (len(window) + missing)


def _judge(query: str, candidates: list[KnowledgeHit], sims: dict[str, float],
           dense: list[float]) -> list[KnowledgeHit]:
    """The candidates that are about *query*, best first; [] when none is.

    *candidates* come in fusion order; each kept one's ``score`` becomes its
    evidence (meaning lift plus word coverage) and its ``strength``
    "strong", or "weak" (shown as possibly related). The order is the
    evidence: it compares chunks of different libraries on one scale, where
    the fusion ranked each library's best chunk alike.
    """
    from kazma_core.memory.query_terms import content_terms, coverage

    if not candidates:
        return []
    if sims:
        background = _question_background(dense)
        cov_weight, floor, strong, gap = _COVERAGE_WEIGHT, _EVIDENCE_FLOOR, _EVIDENCE_STRONG, _EVIDENCE_GAP
    else:
        background = 0.0
        cov_weight, floor, strong, gap = 1.0, _WORDS_ONLY_FLOOR, 1.0, _WORDS_ONLY_GAP
    terms = content_terms(query)
    scored: list[tuple[KnowledgeHit, float]] = []
    for hit in candidates:
        sim = sims.get(hit.chunk_id)
        lift = sim - background if sim is not None else 0.0
        cov = coverage(terms, f"{hit.document_title}\n{hit.content}", asked=query)
        scored.append((hit, lift + cov_weight * cov))
    passing = [row for row in scored if row[1] >= floor]
    if not passing:
        return []
    best = max(ev for _hit, ev in passing)
    kept = [row for row in passing if row[1] >= best - gap]
    exact = _sole_exact_match(terms, candidates)
    if exact is not None:
        # The one chunk naming everything the question names leads, on the
        # evidence of the best kept chunk: it changes the order of what is
        # kept, never what is kept.
        kept = [(hit, max(ev, best)) if hit is exact else (hit, ev) for hit, ev in kept]
    kept.sort(key=lambda row: (row[0] is exact, row[1]), reverse=True)  # stable: fusion order breaks a tie
    for hit, ev in kept:
        hit.score = round(ev, 4)
        hit.strength = "strong" if ev >= strong else "weak"
    return [hit for hit, _ev in kept]


def _sole_exact_match(terms: list[str], candidates: list[KnowledgeHit]) -> KnowledgeHit | None:
    """The one candidate holding every content word of the question, when one
    of those words is in no other candidate (an identifier: a service, a code,
    a version); else None.

    Meaning search is weak at exact identifiers. The KB-Q01 soak (2026-10-16)
    asked "Which port does zqfmbfjvdv listen on?" of a library holding five
    lines like "zqtkjhghfc listens on port 5997": the answer was the keyword
    index's first hit by a wide margin and the only chunk naming zqfmbfjvdv,
    but the five look-alikes were nearer by meaning and word coverage weighs
    0.12, so it ranked 6th and the top 5 left it out.
    """
    from kazma_core.memory.query_terms import mentions

    if len(terms) < 2:
        return None
    texts = [(hit, f"{hit.document_title}\n{hit.content}") for hit in candidates]
    full = [(hit, text) for hit, text in texts if all(mentions(text, [t]) for t in terms)]
    if len(full) != 1:
        return None
    exact = full[0][0]
    others = [text for hit, text in texts if hit is not exact]
    if not any(not any(mentions(text, [t]) for text in others) for t in terms):
        return None
    return exact


def _vector_dir_for(store: KnowledgeStore) -> str:
    """Where a library's meaning vectors live.

    ``KAZMA_VECTOR_PATH`` when the operator set it, else beside the chunks'
    database: for the install's store that is ``data_dir()/vector_memory``,
    as always, and a store opened elsewhere (a test's temporary database)
    keeps its vectors with it instead of writing into the install's.
    """
    if (os.environ.get("KAZMA_VECTOR_PATH") or "").strip():
        return vector_memory_path()
    return str(Path(store.path).resolve().parent / "vector_memory")


class KnowledgePublishError(RuntimeError):
    """One or more pages of an index call failed to publish (KB-E02).

    ``failures`` holds ``(source_url, error)``; ``new`` and ``unchanged``
    count the chunks of the pages that did publish. A failed page keeps its
    previous version: it is never counted as unchanged.
    """

    def __init__(self, failures: list[tuple[str, BaseException]], new: int, unchanged: int) -> None:
        self.failures = failures
        self.new = new
        self.unchanged = unchanged
        first = failures[0][1] if failures else None
        super().__init__(
            f"{len(failures)} page(s) could not be stored"
            + (f": {type(first).__name__}: {first}" if first is not None else "")
        )


class KnowledgeSearchUnavailable(RuntimeError):
    """No layer of a Knowledge search could answer it: the keyword index
    failed, and meaning search was unavailable or failed as well. A
    failure, never "nothing matched" (a failed keyword index read as an
    empty answer, and the page said "no hits")."""


class KnowledgeResults(list):
    """The hits of one Knowledge search, best first, and what it could not
    read. ``failed`` names each layer that should have answered and did not
    (``keyword:<library>``, ``meaning:<library>``) while another layer
    still answered: the answer is ``partial`` -- it may miss what those
    layers hold. Meaning search that is not set up (no vector store or no
    embedder) is not a failure: the library answers by keyword, as its page
    says."""

    def __init__(self, hits: Any = (), *, failed: Any = ()) -> None:
        super().__init__(hits)
        self.failed: tuple[str, ...] = tuple(failed)

    @property
    def partial(self) -> bool:
        return bool(self.failed)


@dataclass(slots=True)
class KnowledgeHit:
    """A single ranked retrieval result from a Knowledge Library."""

    chunk_id: str
    content: str
    # Higher = better: the relevance evidence a library search ranks by
    # (``_judge``), or the fused RRF score of a document-scoped search.
    score: float
    library_id: str
    source_url: str
    document_title: str
    section_header: str
    chunk_index: int
    has_code: bool
    metadata: dict[str, Any] = field(default_factory=dict)
    document_id: str | None = None
    version_id: str | None = None
    citation_label: str = ""
    #: "strong", or "weak" (shown as possibly related); "" for a
    #: document-scoped search, which is not judged.
    strength: str = ""


class KnowledgeIndex:
    """Per-library vector + lexical retrieval with RRF blending.

    Use :func:`get_knowledge_index` (or :func:`knowledge_index_for` with a
    store) for the one instance per store; a second instance kept its own
    collection handles and failed on a collection the first had dropped
    (KB-E12).
    """

    def __init__(self, store: KnowledgeStore | None = None) -> None:
        self._store = store or get_knowledge_store()
        # Lazy per-library VectorStore cache.  Created on first access for a
        # given library_id and reused thereafter.
        self._vector_stores: dict[str, VectorStore] = {}
        self._persist_dir = _vector_dir_for(self._store)
        #: Chunks a repair pass found missing their vector and had no time
        #: left to embed, ``(characters, library, chunk id)``, with the
        #: library each was found in: the next pass embeds them before it
        #: measures again (:meth:`backfill_vectors`).
        self._carried: list[tuple[int, str, str]] = []
        self._carried_generations: dict[str, str] = {}

    @property
    def store(self) -> KnowledgeStore:
        return self._store

    # ------------------------------------------------------------------
    # Vector store management
    # ------------------------------------------------------------------

    def _vector_store_for(self, library_id: str) -> VectorStore:
        """Return the per-library ChromaDB VectorStore (created lazily).

        Each library is a separate ChromaDB collection named
        ``kazma_kb_<library_id>``, persisted under the shared vector memory
        path, so deleting a library is a single ``drop_collection``.
        """
        if library_id in self._vector_stores:
            return self._vector_stores[library_id]
        vs = self._open_vector_store(library_id)
        self._vector_stores[library_id] = vs
        return vs

    @staticmethod
    def _collection_name(library_id: str) -> str:
        """The library id as a Chroma collection name: the one rule for every
        name built from an id (``knowledge.library_name_part``), which keeps
        the "." that marks a library of a space other than the owner's."""
        from kazma_core.stores.knowledge import library_name_part

        return f"kazma_kb_{library_name_part(library_id)}"

    def _open_vector_store(self, library_id: str) -> VectorStore:
        """A (not yet connected) store for the library's collection."""
        return VectorStore(collection_name=KnowledgeIndex._collection_name(library_id),
                           persist_dir=self._persist_dir)

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    def purge_source(self, library_id: str, source_url: str) -> int:
        """Remove all SQLite/FTS + Chroma rows for one URL (an explicit purge)."""
        if not source_url:
            return 0
        old_ids = self._store.list_chunk_ids_for_source(library_id, source_url)
        n = self._store.delete_chunks_for_source(library_id, source_url)
        if old_ids:
            self._retire_vectors(library_id, old_ids, f"purged page {source_url[:120]}")
        if n:
            logger.info(
                "[KnowledgeIndex] Purged %d chunks for library=%s url=%s",
                n,
                library_id,
                source_url[:80],
            )
        return n

    def page_gone(self, library_id: str, source_url: str, http_status: int | None, *,
                  generation: str | None = None) -> dict[str, Any]:
        """A crawl found a page missing: :meth:`KnowledgeStore.page_gone`
        records it or takes it out of the library in one transaction
        (refused when the library is no longer *generation*, when given); a
        page taken out loses its meaning vectors here. A vector this cannot
        drop is a WARNING; the repair sweep removes vectors whose chunk is
        gone."""
        result = self._store.page_gone(library_id, source_url, http_status, generation=generation)
        self._retire_vectors(library_id, result["retired_ids"], f"removed page {source_url[:120]}")
        return result

    def retire_page(self, library_id: str, source_url: str, *, keeper: str,
                    generation: str | None = None) -> dict[str, Any]:
        """A page whose text the library now holds under *keeper*:
        :meth:`KnowledgeStore.retire_page` takes it out in one transaction
        (left when the library does not hold *keeper*; refused when the
        library is no longer *generation*, when given), and its meaning
        vectors go here (a vector this cannot drop is a WARNING; the repair
        sweep removes vectors whose chunk is gone)."""
        result = self._store.retire_page(library_id, source_url, keeper=keeper, generation=generation)
        self._retire_vectors(library_id, result["retired_ids"], f"retired page {source_url[:120]}")
        return result

    def _remove_unheld_vectors(self, library_id: str, ids: Any) -> int:
        """Remove the vectors of *ids* that no searchable chunk of the
        library existing now stands behind; returns how many were asked to
        go. The one rule for removing a library's vectors, read under its
        copies lock (``KnowledgeStore.copies``) at the moment they go: a
        library made again under the id keeps every vector it holds (a late
        cleanup took the new library's vectors of the same page), and with no
        library at all nothing is touched -- its delete removes the whole
        collection (:meth:`clear_vectors`). A failing collection raises, and
        a decision that no longer stands at the removal raises
        :class:`~kazma_core.stores.knowledge.CopiesMoved` (nothing removed):
        the last check and the removal are one step
        (``CopiesHeld.removing``)."""
        ids = [str(i) for i in ids if i]
        if not ids:
            return 0
        with self._store.copies(library_id) as held:
            if held.generation is None:
                return 0
            gone = sorted(set(ids) - self._store.held_chunk_ids(library_id, ids))
            if not gone:
                return 0
            vs = self._vector_store_for(library_id)
            if not vs.available:
                return 0
            with held.removing():
                return vs.delete_many(gone)

    def _retire_vectors(self, library_id: str, ids: Any, what: str) -> None:
        """:meth:`_remove_unheld_vectors`, best effort: a collection that
        refuses (Chroma raises its own error types) leaves them to the
        repair sweep, which removes vectors whose chunk is gone -- a
        WARNING, never a failed publication. A decision that moved under it
        is made again (``knowledge.decided_again``)."""
        try:
            decided_again(lambda: self._remove_unheld_vectors(library_id, ids))
        except Exception as exc:
            logger.warning("[KnowledgeIndex] the vectors of %s stay until the repair sweep: %s", what, exc)

    def index(
        self,
        library_id: str,
        chunks: list[dict[str, Any]],
        *,
        force: bool = False,
        on_vectors: Any = None,
        generation: str | None = None,
    ) -> tuple[int, int]:
        """Publish the pages of a batch of chunks, one transaction per page.

        Each chunk dict carries: ``content``, ``content_hash``, ``source_url``,
        ``document_title``, ``section_header``, ``chunk_index``, ``has_code``
        (see ``chunk_to_dict``). Per ``source_url`` the page is published by
        :meth:`KnowledgeStore.publish_page` (KB-E02): unchanged when its
        ``(id, hash)`` sequence equals what is stored, else the old version
        replaced by the new one in one transaction. Vectors are written after
        the page committed, only while the library still exists (a deleted
        library's crawl must not re-create its collection).

        Returns ``(new_count, unchanged_count)`` in chunks. A page that could
        not be stored raises :class:`KnowledgePublishError` after the other
        pages were published -- it is never counted as unchanged; a library
        that no longer exists raises
        :class:`~kazma_core.stores.knowledge.KnowledgeLibraryGone`, as does
        one deleted and made again since *generation*
        (``KnowledgeStore.library_generation``), when it is given.
        """
        if not chunks:
            return (0, 0)

        # Group by source URL for page-level publication.
        by_url: dict[str, list[dict[str, Any]]] = {}
        for c in chunks:
            url = str(c.get("source_url") or "").strip()
            if not url:
                continue
            by_url.setdefault(url, []).append(c)

        new_count = 0
        unchanged = 0
        pages_unchanged = 0
        published: list[dict[str, Any]] = []
        failures: list[tuple[str, BaseException]] = []
        for url, url_chunks in by_url.items():
            try:
                result = self._store.publish_page(
                    library_id, url, url_chunks, force=force,
                    **({"generation": generation} if generation is not None else {}))
            except KnowledgeLibraryGone:
                raise
            except Exception as exc:
                logger.warning(
                    "[KnowledgeIndex] page not stored library=%s url=%s: %s: %s",
                    library_id, url[:80], type(exc).__name__, exc,
                )
                failures.append((url, exc))
                continue
            # Every page of the call goes into the library the first one did.
            generation = generation or result.get("generation")
            if result["outcome"] == "unchanged":
                unchanged += len(url_chunks)
                pages_unchanged += 1
                continue
            new_count += len(result["new_ids"])
            published.append(result)

        if published:
            # Written only while the library is still the one the pages went
            # into: a deleted one's crawl must not re-create its collection,
            # and one made again keeps its own (raises KnowledgeLibraryGone).
            self._write_vectors(library_id, published, on_vectors, generation=generation)

        logger.info(
            "[KnowledgeIndex] Indexed library=%s: %d new chunks, %d unchanged "
            "(%d pages published, %d unchanged, %d failed)",
            library_id, new_count, unchanged, len(published), pages_unchanged, len(failures),
        )
        if failures:
            raise KnowledgePublishError(failures, new_count, unchanged)
        return (new_count, unchanged)

    #: Chunks embedded per vector-store call. A long page is hundreds of
    #: chunks and minutes of embedding; each batch reports progress
    #: (``on_vectors(done, total)``) so a crawl indexing one is seen moving
    #: -- the research/crawl monitor called RFC 9110's 633 chunks a stall.
    _VECTOR_BATCH = 64

    def _write_vectors(self, library_id: str, published: list[dict[str, Any]],
                       on_vectors: Any = None, *, generation: str | None) -> None:
        """Retire the replaced pages' vectors and embed the new chunks, every
        batch with the one embedder pinned for the publication (a model
        saved meanwhile leaves them tagged with the model that made them;
        the repair sweep makes them again with the new one).

        Each batch is written under the library's copies lock while the
        library is still *generation* (``KnowledgeStore.writing_copies``):
        a delete drops the collection under the same lock after the
        library's rows are gone, so a write never lands after it, and a
        library made again under the id is never written into by the old
        one's publisher (raises :class:`KnowledgeLibraryGone`).

        Best effort otherwise: a chunk the vector store did not take is
        embedded by the repair sweep; keyword search reaches it meanwhile.
        """
        retired = [i for page in published for i in page["retired_ids"]]
        self._retire_vectors(library_id, retired, f"the replaced pages of {library_id}")
        chunks = [chunk for page in published for chunk in page.get("chunks", []) if chunk.get("content")]
        if not chunks:
            return
        if generation is None:
            raise KnowledgeLibraryGone(f"knowledge library {library_id!r} no longer exists")
        step = self._VECTOR_BATCH
        made = 0
        pin = None  # one embedder for the whole publication (VectorStore.pin)
        for start in range(0, len(chunks), step):
            try:
                with self._store.writing_copies(library_id, generation):
                    vs = self._vector_store_for(library_id)
                    pin = pin or (vs.pin() if vs.available else None)
                    if pin is None:
                        logger.info("[KnowledgeIndex] meaning search unavailable — chunks stored for keyword "
                                    "search only until the repair sweep embeds them")
                        return
                    made += vs.index_many([
                        (chunk["id"], chunk["content"], self._chunk_vector_metadata(library_id, chunk, pin.identity))
                        for chunk in chunks[start:start + step]], pin=pin)
            except KnowledgeLibraryGone:
                raise
            except Exception as exc:
                logger.warning("[KnowledgeIndex] ChromaDB index failed for library %s: %s; the repair "
                               "sweep embeds them", library_id, exc)
                return
            if on_vectors is not None:  # how far through the page: the crawl is seen moving
                on_vectors(min(start + step, len(chunks)), len(chunks))
        if made < len(chunks):
            # The embedder answered with nothing for some: said, never a
            # page counted as embedded (the repair sweep retries them, and
            # fails the library when it makes none).
            # The "Indexed library=" line after names the library.
            logger.warning("[KnowledgeIndex] the embedder made %d of %d vector(s) for a page's chunks; the "
                           "repair sweep embeds the rest", made, len(chunks))

    def publish_document_version(
        self,
        *,
        tenant_id: str,
        library_id: str,
        document_id: str,
        version_id: str,
        source_sha256: str,
        chunks: list[dict[str, Any]],
        admit: bool = True,
        sequence: int = 0,
        minimum_sequence: int = 0,
        restore_publication: str = "",
        generation: str | None = None,
        vectors: bool = True,
        space_share: Any = ...,
    ) -> dict[str, Any]:
        """Publish through the existing SQLite/FTS/vector retrieval stack
        (new text admitted as ``KnowledgeStore.publish_document_version``
        says; *admit* False only to put back a version a failed publication
        replaced; *sequence* and *generation* as it says). With *vectors*
        False only the rows are written: the caller writes the vectors
        (:meth:`write_published_vectors`) once it no longer holds the
        document -- a Documents publication embeds outside its hold."""
        result = self._store.publish_document_version(
            tenant_id=tenant_id,
            library_id=library_id,
            document_id=document_id,
            version_id=version_id,
            source_sha256=source_sha256,
            chunks=chunks,
            admit=admit,
            sequence=sequence,
            minimum_sequence=minimum_sequence,
            restore_publication=restore_publication,
            generation=generation,
            space_share=space_share,
        )
        if vectors:
            self.write_published_vectors(library_id, document_id, version_id, chunks, result)
        return result

    def write_published_vectors(self, library_id: str, document_id: str, version_id: str,
                                chunks: list[dict[str, Any]], result: dict[str, Any]) -> None:
        """The meaning vectors of a document publication
        (:meth:`publish_document_version`'s *result*): the replaced
        version's retired, the new chunks embedded while the library is
        still the one published into (raises :class:`KnowledgeLibraryGone`
        when it is not). Best effort otherwise, as every publication's."""
        self._retire_vectors(library_id, result["retired_ids"], f"a replaced version of document {document_id}")
        if result["published"]:
            page = {"retired_ids": [], "chunks": [
                {**chunk, "document_id": document_id, "version_id": version_id} for chunk in chunks]}
            self._write_vectors(library_id, [page], generation=result["generation"])

    def settle_withdrawn_vectors(self, library_id: str, document_id: str, withdrawn: dict[str, Any]) -> None:
        """The meaning vectors after ``KnowledgeStore.withdraw_document_publication``
        (run once the caller let the Documents record go): the vectors of
        the rows no longer searchable go where no searchable chunk stands
        behind them, and a version put back is embedded, only while the
        library is still the one it was put back into. Best effort, as a
        publication's: the repair sweep finishes what this could not."""
        if not withdrawn.get("withdrawn"):
            return
        self._retire_vectors(library_id, withdrawn["retired_ids"], f"a withdrawn publication of {document_id}")
        if withdrawn.get("restored"):
            page = {"retired_ids": [], "chunks": withdrawn["restored"]}
            try:
                self._write_vectors(library_id, [page], generation=withdrawn["generation"])
            except KnowledgeLibraryGone:
                logger.info("[KnowledgeIndex] library %s was deleted after document %s was put back; its "
                            "vectors are not written", library_id, document_id)

    def retire_vectors(self, library_id: str, ids: Any, what: str) -> None:
        """Remove the meaning vectors of *ids* that no searchable chunk stands
        behind any more (:meth:`_retire_vectors`): best effort."""
        self._retire_vectors(library_id, ids, what)

    def unindex_document(
        self, *, tenant_id: str, library_id: str, document_id: str,
        generation: str | None = None, sequence: int = 0, later: list[str] | None = None,
    ) -> int:
        """Tombstone one document and remove its physical vector entries.

        *generation*, when given, is the library the unindex was asked for:
        the rows go only while it is still the library of the id, checked
        inside their transaction (``KnowledgeStore.unindex_document`` raises
        :class:`~kazma_core.stores.knowledge.KnowledgeLibraryGone`, nothing
        removed), and the vectors only where the library existing now holds
        no chunk behind them (:meth:`_retire_vectors`). *sequence*: the
        unindex's place in the document's order
        (``KnowledgeStore.unindex_document``). With *later* the ids are
        added to it and their vectors left to the caller
        (:meth:`retire_vectors`), once it holds no document: opening a
        collection can load the embedder."""
        identifiers = self._store.unindex_document(
            tenant_id=tenant_id,
            library_id=library_id,
            document_id=document_id,
            generation=generation,
            sequence=sequence,
        )
        if later is not None:
            later.extend(identifiers)
        else:
            self._retire_vectors(library_id, identifiers, f"unindexed document {document_id}")
        return len(identifiers)

    def prune_sources_not_in(
        self,
        library_id: str,
        keep_urls: set[str] | list[str],
        *,
        candidate_urls: set[str] | list[str] | None = None,
    ) -> int:
        """Delete indexed URLs that are no longer in the keep set.

        Args:
            library_id: Library to prune.
            keep_urls: URLs that must remain (e.g. just discovered).
            candidate_urls: If set, only consider pruning URLs in this set
                (typically: previously indexed URLs that fall under the seed
                scope). When None, any library URL not in keep_urls is removed.

        Returns:
            Number of source URLs purged.
        """
        keep = {str(u).strip() for u in (keep_urls or set()) if str(u).strip()}
        if candidate_urls is None:
            try:
                existing = set(self._store.list_source_urls(library_id))
            except Exception:
                existing = set()
            to_drop = existing - keep
        else:
            cand = {str(u).strip() for u in candidate_urls if str(u).strip()}
            to_drop = cand - keep
        dropped = 0
        for url in sorted(to_drop):
            try:
                n = self.purge_source(library_id, url)
                if n:
                    dropped += 1
            except Exception as exc:
                logger.warning(
                    "[KnowledgeIndex] prune failed library=%s url=%s: %s",
                    library_id,
                    url[:80],
                    exc,
                )
        if dropped:
            logger.info(
                "[KnowledgeIndex] Pruned %d gone URLs from library=%s",
                dropped,
                library_id,
            )
        return dropped

    def delete_library(self, library_id: str, *, generation: str | None = None) -> bool:
        """Delete a library's chunks and keyword rows, then drop its
        ChromaDB collection; True when the library existed.

        The vectors' removal is owed (``knowledge_removals_due``) before
        anything goes and cleared only once the collection is confirmed
        gone: a collection that could not be dropped used to be logged and
        forgotten, and nothing visited it again (the repair sweep walks the
        libraries that exist). The catalog goes first, then the collection
        under the library's copies lock (:meth:`clear_vectors`), so a page
        published under the delete is refused or dropped with it. A removal
        that fails is owed again: a repair pass that ran meanwhile, finding
        the library whole, may have cleared the debt. Callers that answer an
        operator go through
        :func:`kazma_core.stores.knowledge_lifecycle.delete_library`, which
        also stops at a running crawl, tells the Documents platform and
        removes the fetched pages.

        *generation*: the library the delete was asked for (read now when
        not given). Its rows go only while it is still the library of the id
        (``KnowledgeStore.delete_library``): a delete delayed past another
        one never removes the library made again meanwhile, and the
        collection is then cleared of only what that library does not hold.
        """
        if generation is None:
            generation = self._store.library_generation(library_id)
        deleted = False
        if generation is not None:
            self._store.owe_removal(library_id, "vectors", generation)
            deleted = self._store.delete_library(library_id, generation)
        cleared = self.clear_vectors(library_id)
        if generation is not None:
            if cleared:
                self._store.removal_done(library_id, "vectors", generation)
            else:
                self._store.owe_removal(library_id, "vectors", generation)
        return deleted

    def clear_vectors(self, library_id: str) -> bool:
        """Remove what the library existing now does not hold from its
        collection: the whole collection when no library of this id exists,
        else every vector no searchable chunk of it stands behind (a
        library made again under the id keeps its own). Decided and done
        under the library's copies lock (``KnowledgeStore.copies``), so a
        library made again while it runs is never erased; a decision that
        no longer stands at the removal, checked as one step with it
        (``CopiesHeld.removing``), removes nothing and is made again
        (``knowledge.decided_again``). True only
        when confirmed; a failure is a WARNING and False (the removal stays
        owed)."""
        try:
            return decided_again(lambda: self._clear_vectors_once(library_id))
        except CopiesMoved:
            logger.info("[KnowledgeIndex] the vectors of library %s kept changing while their removal was "
                        "decided; the next pass decides again", library_id)
            return False

    def _clear_vectors_once(self, library_id: str) -> bool:
        with self._store.copies(library_id) as held:
            if held.generation is None:
                return self._drop_collection(library_id, held)
            try:
                vs = self._vector_store_for(library_id)
                if not vs.available:
                    return chroma_local.collection_on_disk(self._persist_dir,
                                                           self._collection_name(library_id)) is False
                self._remove_unheld_vectors(library_id, list(vs.models()))
                return True
            except CopiesMoved:
                raise
            except Exception as exc:  # Chroma raises its own types
                logger.warning("[KnowledgeIndex] the stale vectors of library %s were not removed (%s: %s); "
                               "the removal stays owed", library_id, type(exc).__name__, exc)
                return False

    def _drop_collection(self, library_id: str, held: Any) -> bool:
        """Drop the collection of a library that no longer exists; True only
        when it is confirmed gone. Under its copies lock (:meth:`clear_vectors`),
        and only while *held* (the hold that found no library) still stands
        at the drop, checked as one step with it (``CopiesHeld.removing``:
        a writer reached while the check reads is seen, one reached during
        the drop is refused): else
        :class:`~kazma_core.stores.knowledge.CopiesMoved` and nothing is
        dropped.

        The collection is opened when this process never used it: dropping
        only a cached one left every library deleted after a restart, before
        anyone searched it, with its vectors on disk for good. A store that
        cannot be opened has dropped nothing, unless its catalog shows the
        collection is not there (:func:`chroma_local.collection_on_disk`:
        an install with no vector store at all has nothing to remove).
        """
        with held.removing():
            vs = self._vector_stores.pop(library_id, None) or self._open_vector_store(library_id)
            try:
                if vs.drop():
                    logger.info("[KnowledgeIndex] dropped the meaning vectors of library %s", library_id)
                    return True
            except Exception as exc:  # Chroma raises its own types
                logger.warning("[KnowledgeIndex] could not drop the meaning vectors of library %s (%s: %s); "
                               "the removal stays owed", library_id, type(exc).__name__, exc)
                return False
        if chroma_local.collection_on_disk(self._persist_dir, self._collection_name(library_id)) is False:
            return True
        logger.warning("[KnowledgeIndex] the meaning vectors of library %s were not dropped: the vector "
                       "store cannot be opened; the removal stays owed", library_id)
        return False

    # ------------------------------------------------------------------
    # Search (two-layer RRF)
    # ------------------------------------------------------------------

    async def search(
        self,
        query: str,
        library_id: str,
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[KnowledgeHit]:
        """Async façade over :meth:`search_sync`, run off the event loop.

        The work is SQLite FTS, a vector query and the query embedding — all
        blocking. These façades used to run it inline on the loop that serves
        every SSE and WebSocket stream (AGENTS.md §26E).
        """
        return await asyncio.to_thread(
            self.search_sync, query, library_id, top_k=top_k, tenant_id=tenant_id
        )

    @staticmethod
    def _limit(top_k: Any) -> int:
        try:
            value = int(top_k or 5)
        except (TypeError, ValueError):
            value = 5
        return max(1, min(MAX_TOP_K, value))

    def search_sync(
        self,
        query: str,
        library_id: str,
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[KnowledgeHit]:
        """Semantic + lexical search scoped to one library, judged on
        evidence (:func:`_judge`): [] when nothing is about the question.

        Args:
            query:      Natural-language query.
            library_id: Library to search (hard scoping).
            top_k:      Maximum hits to return (1 to :data:`MAX_TOP_K`).

        Returns:
            Ranked :class:`KnowledgeHit` list, best first.
        """
        if not query or not query.strip():
            return KnowledgeResults()
        library = (
            self._store.get_library_for_tenant(library_id, tenant_id)
            if tenant_id is not None
            else self._store.get_library(library_id)
        )
        if library is None:
            return KnowledgeResults()
        # The id the lookup resolved (Spaces S1-13), never the one asked for.
        return self._search_libraries(query, [library["id"]], self._limit(top_k))

    def _keyword_layer(self, query: str, library_id: str, limit: int, failed: list[str], *,
                       document_id: str | None = None) -> list[tuple[str, float]] | None:
        """One library's keyword candidates, or None when its keyword index
        failed (recorded in *failed*: the search says so, never "no
        match")."""
        try:
            return self._store.fts_search(query, library_id, limit=limit, document_id=document_id)
        except KnowledgeKeywordSearchFailed:
            failed.append(f"keyword:{library_id}")
            return None

    def _gather(
        self, query: str, library_ids: list[str], limit: int,
    ) -> tuple[dict[str, list[tuple[str, float]]], dict[str, float], list[float], list[str]]:
        """Every candidate the libraries hold for *query*.

        Returns the layers for the fusion (each library's meaning and
        keyword lists), the cosine of each candidate whose vector the active
        embedder made -- a keyword-only candidate is measured by its stored
        vector too -- every meaning score the searches saw (the question's
        background, :func:`_question_background`), and the layers that
        failed. The question is embedded once per embedder, whatever the
        number of libraries: each library is searched with a question vector
        its own embedder made, and only its vectors that embedder made
        (KB-E03) -- never a vector of one model against another's.
        Raises :class:`KnowledgeSearchUnavailable` when a layer failed and
        none answered.
        """
        layers: dict[str, list[tuple[str, float]]] = {}
        sims: dict[str, float] = {}
        dense: list[float] = []
        failed: list[str] = []
        answered = False
        qvecs: dict[str, list[float] | None] = {}
        for lib_id in library_ids:
            lexical = self._keyword_layer(query, lib_id, limit * _CANDIDATES_PER_HIT, failed)
            answered = answered or lexical is not None
            lexical = lexical or []
            semantic: list[tuple[str, float]] = []
            vs = self._vector_store_for(lib_id)
            # One embedder for this library's part: the question is encoded,
            # filtered and compared with the model pinned, whatever is saved
            # in Settings meanwhile (KB-E03).
            pin = vs.pin() if vs.available else None
            if pin is not None:
                identity = pin.identity
                if identity not in qvecs:
                    qvecs[identity] = vs.encode_query(query, pin=pin)
                qvec = qvecs[identity]
                try:
                    if not qvec:
                        raise VectorSearchFailed("the embedder made no vector of the question")
                    semantic = self._meaning_layer(vs, pin, query, qvec, limit * _CANDIDATES_PER_HIT)
                    answered = True
                except VectorSearchFailed as exc:
                    logger.info("[KnowledgeIndex] meaning search of %s failed: %s", lib_id, exc)
                    failed.append(f"meaning:{lib_id}")
                if qvec and (semantic or lexical):
                    # A failing lookup is logged and answers nothing: the
                    # candidates are judged by their words.
                    held = {chunk_id for chunk_id, _score in semantic}
                    missing = [chunk_id for chunk_id, _score in lexical if chunk_id not in held]
                    sims.update(vs.similarities(qvec, missing, model=identity) if missing else {})
                    sims.update(dict(semantic))
                    dense.extend(score for _chunk_id, score in semantic)
            if semantic:
                # Per-library layer names keep contributions from colliding
                # in the fusion map (chunk ids are globally unique).
                layers[f"semantic:{lib_id}"] = semantic
            if lexical:
                layers[f"lexical:{lib_id}"] = lexical
        if failed and not answered:
            raise KnowledgeSearchUnavailable(
                "Knowledge search could not run: the keyword index could not be read and meaning "
                "search could not answer")
        return layers, sims, dense, failed

    def _meaning_layer(self, vs: VectorStore, pin: Any, query: str, qvec: list[float], limit: int, *,
                       also: dict[str, Any] | None = None) -> list[tuple[str, float]]:
        """One collection's meaning candidates for *qvec*, made by the
        *pin*'s model and compared only with vectors that model made: the
        collection unfiltered while it holds that model's vectors alone
        (:meth:`_model_filter`), read again with the model's filter when a
        model was saved while it was read -- the new model's vectors may
        have been written into it meanwhile. *also* narrows it further (a
        document). Raises ``VectorSearchFailed``."""
        conditions = [c for c in (self._model_filter(vs, pin.identity), also) if c]
        where = conditions[0] if len(conditions) == 1 else {"$and": conditions} if conditions else None
        found = vs.query(query, limit=limit, embedding=qvec, where=where, strict=True)
        if pin.outdated() and not any("model" in c for c in conditions):
            narrowed = [{"model": pin.identity}, *conditions]
            where = narrowed[0] if len(narrowed) == 1 else {"$and": narrowed}
            found = vs.query(query, limit=limit, embedding=qvec, where=where, strict=True)
        return list(found)

    def _search_libraries(self, query: str, library_ids: list[str], limit: int) -> KnowledgeResults:
        """The candidates of *library_ids* that are about *query*, best first."""
        layers, sims, dense, failed = self._gather(query, library_ids, limit)
        if failed:  # each failure was logged where it happened
            logger.info("[KnowledgeIndex] a search answered without %s", ", ".join(failed))
        if not layers:
            return KnowledgeResults(failed=failed)
        candidates = self._hydrate(self._rrf_blend(layers, top_n=None))
        return KnowledgeResults(_judge(query, candidates, sims, dense)[:limit], failed=failed)

    async def search_document(
        self,
        query: str,
        *,
        tenant_id: str,
        library_id: str,
        document_id: str,
        top_k: int = 5,
    ) -> list[KnowledgeHit]:
        """Async façade over :meth:`search_document_sync`, run off the event loop."""
        return await asyncio.to_thread(
            self.search_document_sync,
            query,
            tenant_id=tenant_id,
            library_id=library_id,
            document_id=document_id,
            top_k=top_k,
        )

    def search_document_sync(
        self,
        query: str,
        *,
        tenant_id: str,
        library_id: str,
        document_id: str,
        top_k: int = 5,
    ) -> list[KnowledgeHit]:
        """Hybrid-search only the active version of one explicitly scoped
        document: :class:`KnowledgeResults`, partial or unavailable as
        :meth:`search_sync` says it."""
        if self._store.get_library_for_tenant(library_id, tenant_id) is None:
            return KnowledgeResults()
        limit = self._limit(top_k)
        failed: list[str] = []
        semantic, lexical = self._raw_layers(
            library_id, query, limit, document_id=document_id, failed=failed
        )
        blended = self._rrf_blend(
            {"semantic": semantic, "lexical": lexical}, top_n=limit
        )
        return KnowledgeResults([
            hit
            for hit in self._hydrate(blended)
            if hit.document_id == document_id
        ], failed=failed)

    def _raw_layers(
        self,
        library_id: str,
        query: str,
        limit: int,
        *,
        document_id: str | None = None,
        failed: list[str] | None = None,
    ) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
        """Collect the raw per-layer (semantic, lexical) results for one library.

        Factored out so :meth:`search_all` can pool raw layers across many
        libraries into a single RRF pass (fusing already-blended per-library
        results would double-count the RRF contribution). Meaning search
        reads only vectors the active embedder made (KB-E03). A layer that
        fails is named in *failed*; when none answered,
        :class:`KnowledgeSearchUnavailable` is raised.
        """
        failed = [] if failed is None else failed
        answered = False
        semantic: list[tuple[str, float]] = []
        vs = self._vector_store_for(library_id)
        pin = vs.pin() if vs.available else None  # one embedder for the question, its filter and its comparison
        if pin is not None:
            try:
                qvec = vs.encode_query(query, pin=pin)
                if not qvec:
                    raise VectorSearchFailed("the embedder made no vector of the question")
                semantic = self._meaning_layer(vs, pin, query, qvec, limit * 4,
                                               also={"document_id": document_id} if document_id is not None else None)
                answered = True
            except VectorSearchFailed as exc:
                logger.info("[KnowledgeIndex] meaning search of %s failed: %s", library_id, exc)
                failed.append(f"meaning:{library_id}")
        lexical = self._keyword_layer(query, library_id, limit * 4, failed, document_id=document_id)
        if lexical is None and not answered:
            raise KnowledgeSearchUnavailable(
                "Knowledge search could not run: the keyword index could not be read and meaning "
                "search could not answer")
        return semantic, lexical or []

    @staticmethod
    def _model_filter(vs: VectorStore, identity: str) -> dict[str, Any] | None:
        """The filter a library's meaning search needs: none when every
        vector of its collection is the active embedder's (the collection
        holds that library alone), else the embedder's tag (KB-E03).

        Chroma's metadata filter costs more than the search it narrows
        (KB-Q01, 10,000 vectors: 40 ms a query with the library and model
        filter, 30 ms with the model alone, 4 ms with none; 40 of 40 planted
        answers found each way), so it is asked only while another
        embedder's vectors are still there (:meth:`VectorStore.only_model`,
        which answers False -- the filter -- when it cannot tell).
        """
        return None if vs.only_model(identity) else {"model": identity}

    def _hydrate(self, blended: list[tuple[str, float]]) -> list[KnowledgeHit]:
        """Join RRF-ranked chunk IDs back to full content + provenance."""
        if not blended:
            return []
        chunk_ids = [chunk_id for chunk_id, _score in blended]
        full = self._store.get_chunks_by_ids(chunk_ids)
        # Preserve RRF order; drop any ID that has no row (shouldn't happen).
        hits: list[KnowledgeHit] = []
        for chunk_id, score in blended:
            row = full.get(chunk_id)
            if not row:
                continue
            hits.append(
                KnowledgeHit(
                    chunk_id=chunk_id,
                    content=row["content"],
                    score=score,
                    library_id=row["library_id"],
                    source_url=row["source_url"],
                    document_title=row["document_title"],
                    section_header=row["section_header"],
                    chunk_index=int(row["chunk_index"]),
                    has_code=bool(row["has_code"]),
                    metadata=dict(row.get("metadata") or {}),
                    document_id=row.get("document_id"),
                    version_id=row.get("version_id"),
                    citation_label=str(
                        (row.get("metadata") or {}).get("citation_label")
                        or row["section_header"]
                    ),
                )
            )
        return hits

    async def search_across(
        self, query: str, library_ids: list[str], *, top_k: int = 5
    ) -> dict[str, list[KnowledgeHit]]:
        """Search multiple libraries, returning per-library hits (no fusion).

        Each library is queried and RRF-blended *independently*; the results
        are returned as a dict keyed by library_id.  Use this when you want
        explicit per-library attribution.  For a single fused ranking across
        libraries, use :meth:`search_all`.
        """
        out: dict[str, list[KnowledgeHit]] = {}
        for lib_id in library_ids:
            out[lib_id] = await self.search(query, lib_id, top_k=top_k)
        return out

    async def search_all(
        self, query: str, library_ids: list[str], *, top_k: int = 5
    ) -> list[KnowledgeHit]:
        """Cross-library search with a single fused RRF pass (async façade, off the loop)."""
        return await asyncio.to_thread(self.search_all_sync, query, library_ids, top_k=top_k)

    def search_all_sync(
        self, query: str, library_ids: list[str], *, top_k: int = 5
    ) -> list[KnowledgeHit]:
        """Cross-library search with a single fused RRF pass.

        Unlike :meth:`search_across`, this pools the raw per-layer (semantic
        + lexical) results from every library into ONE RRF blend, so a hit
        that ranks high across multiple libraries/layers gets the combined
        score.  Fusing already-blended per-library results would double-count
        the RRF contribution, which is why we go back to the raw layers here.

        Sync entry point used by federated search + inject (industry single path).

        Returns a single ranked :class:`KnowledgeHit` list, best first.
        """
        if not query or not query.strip() or not library_ids:
            return []
        return self._search_libraries(query, list(library_ids), self._limit(top_k))

    def nearest_sync(self, query: str, library_ids: list[str], *, top_k: int = 5) -> list[KnowledgeHit]:
        """The passages closest to *query*, though none stands out as about it.

        A search judges each passage against the others (:func:`_judge`), so a
        library of one subject answers "nothing" to a question about that very
        subject. For a caller whose libraries a person chose for this question,
        and who checks each fact against the passage it cites: every hit is
        "weak". Never for a search that decides whether a library is about a
        question."""
        if not query or not query.strip() or not library_ids:
            return []
        limit = self._limit(top_k)
        layers, _sims, _dense, failed = self._gather(query, list(library_ids), limit)
        hits = self._hydrate(self._rrf_blend(layers, top_n=limit)) if layers else []
        for hit in hits:
            hit.strength = "weak"
        return KnowledgeResults(hits, failed=failed)

    # ------------------------------------------------------------------
    # RRF
    # ------------------------------------------------------------------

    @staticmethod
    def _rrf_blend(
        layers: dict[str, list[tuple[str, float]]],
        top_n: int | None,
    ) -> list[tuple[str, float]]:
        """Reciprocal Rank Fusion across an arbitrary number of layers.

        Each layer is a list of ``(chunk_id, raw_score)`` already sorted
        best-first within that layer.  We rank each layer independently,
        sum ``1 / (k + rank)``, and return the top_n by fused score (every
        one when *top_n* is None).
        """
        fused: dict[str, float] = {}
        for _layer_name, scored in layers.items():
            for rank, (chunk_id, _raw) in enumerate(scored, start=1):
                fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (_RRF_K + rank)
        ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
        return ranked if top_n is None else ranked[:top_n]

    # ------------------------------------------------------------------
    # Health / introspection
    # ------------------------------------------------------------------

    def health(self, library_id: str) -> dict[str, Any]:
        """A library's meaning-search coverage, as the repair sweep last
        recorded it, without opening the vector store or loading the
        embedder (KB-S15: listing the libraries created collections and
        loaded the model).

        ``vector_chunks`` counts chunks whose vector carries the active
        embedder's identity (KB-E03) -- raw collection counts reported
        "N of N" over vectors a previous model made. ``state`` is
        ``unknown`` (not checked yet), ``ok``, ``rebuilding`` (fewer than
        all), ``unavailable`` or ``failed``.

        A coverage the sweep recorded on another vector store is not shown
        (KB-Q01): the record lives in knowledge.db, which is backed up, and
        the vectors are not -- a database restored onto a machine without
        them reported every library fully covered while no vector existed.
        The record names the store it measured (``store_id``,
        :func:`~kazma_core.memory.chroma_local.vector_store_id`); a record of
        another store, or of none, is ``unknown`` until the next pass.
        """
        chunks = self._store.count_chunks(library_id)
        status = self._store.vector_status(library_id)
        if status is None:
            covered, state, checked = 0, "unknown", None
        elif status["state"] in ("ok", "rebuilding") and not self._measured_here(status):
            covered, state, checked = 0, "unknown", None
        else:
            covered = min(int(status["covered"]), chunks)
            state = status["state"]
            if state == "ok" and covered < chunks:
                state = "rebuilding"
            checked = status["checked_at"]
        return {
            "library_id": library_id,
            "vector_available": state not in ("unavailable", "failed", "unknown"),
            "state": state,
            "sqlite_chunks": chunks,
            "vector_chunks": covered if state not in ("unavailable", "failed") else 0,
            "checked_at": checked,
            "keyword_index_ok": self._store.fts_problem is None,
            "persist_dir": self._persist_dir,
        }

    def _measured_here(self, status: dict[str, Any]) -> bool:
        """Whether a coverage record was measured on this index's vector
        store (read from the store's id file: no client, no model)."""
        here = chroma_local.vector_store_id(self._persist_dir)
        return bool(here) and status.get("store_id") == here

    def backfill_vectors(self, *, time_budget_s: float = 300.0, batch: int = 16) -> dict[str, Any]:
        """Make each library's vectors match its chunks; one bounded, resumable pass.

        Embeds every active chunk whose vector is missing or was made by
        another embedder (its ``model`` tag is not the active identity,
        KB-E03), and removes every vector with no active chunk behind it.
        The shortest chunks go first, across all libraries. Each library is
        handled on its own (KB-E11): one library whose collection fails is
        recorded in ``failed`` and the others are still repaired. Each
        library's coverage -- chunks whose vector carries the active
        identity -- is recorded for :meth:`health`.

        The libraries are measured longest-unmeasured first
        (``KnowledgeStore.libraries_by_last_check``), and measuring stops at
        :data:`_SCAN_SHARE` of the budget, so the rest is kept for embedding:
        a slow scan of the same old libraries used to take every pass's
        budget while a newer library missing every vector was never reached,
        and the pass then claimed every chunk had its vector. A library not
        measured this pass is counted in ``unmeasured``. What a pass found
        missing and had no time left to embed is carried to the next one
        (at most :data:`_CARRY_MAX` chunks), which embeds it before it
        measures again: one library whose scan alone outlasted the budget
        found its missing chunks every pass and embedded none. An embedder that
        makes no vector for any chunk of a batch fails that library for the
        pass (``not_embedded`` counts the chunks): it used to return empty
        vectors, the pass counted nothing as wrong, and the library read
        "rebuilding" for good while no alert fired.
        """
        started = time.monotonic()
        budget = max(1.0, float(time_budget_s))
        deadline = started + budget
        scan_deadline = started + budget * _SCAN_SHARE
        step = max(1, int(batch))
        report: dict[str, Any] = {"libraries": 0, "embedded": 0, "removed": 0, "missing": 0,
                                  "unavailable": False, "complete": True, "failed": {},
                                  "coverage": {}, "identity": "", "graphs_rebuilt": 0, "text_removed": 0,
                                  "breadths_changed": 0, "unmeasured": 0, "not_embedded": 0}
        stores: dict[str, VectorStore] = {}
        pins: dict[str, Any] = {}  # the embedder each library was measured against
        identities: dict[str, str] = {}
        store_ids: dict[str, str] = {}
        #: The library each id named when it was measured: its vectors are
        #: written only while it still exists (``writing_copies``).
        generations: dict[str, str] = {}
        gone: set[str] = set()  # deleted while the pass ran: nothing of it is recorded
        settled: set[tuple[str, str]] = set()  # in a batch embedded whole, or no longer a chunk
        vanished: set[tuple[str, str]] = set()  # no longer a chunk: nothing to embed
        ctx = {"report": report, "stores": stores, "pins": pins, "identities": identities,
               "generations": generations, "gone": gone, "settled": settled, "vanished": vanished,
               "step": step}
        # First what the last pass found and had no time to embed, each for
        # the library it was found in (a library made again since is not it).
        carried, self._carried = self._carried, []
        generations.update(self._carried_generations)
        self._carried_generations = {}
        carried_done = self._embed_found(carried, deadline, ctx)
        todo: list[tuple[int, str, str]] = []  # (characters, library, chunk id)
        order = self._store.libraries_by_last_check()
        for position, library_id in enumerate(order):
            if time.monotonic() >= scan_deadline:
                report["complete"] = False
                report["unmeasured"] = len(order) - position
                break
            try:
                made = self._store.library_generation(library_id)
                if made is None:
                    continue  # deleted since the list was read
                vs = self._vector_store_for(library_id)
                if not vs.available:
                    report["unavailable"] = True
                    report["complete"] = False
                    chunks = self._store.count_chunks(library_id)
                    self._store.set_vector_status(library_id, identity="", chunks=chunks, covered=0,
                                                  state="unavailable")
                    continue
                pin = vs.pin()
                if pin is None:
                    continue  # let go between the two reads: the next pass measures it
                identity = pin.identity
                report["identity"] = identity
                report["libraries"] += 1
                # A collection made with Chroma's sparser defaults, or one
                # an older build stored text in, is rebuilt from its own
                # vectors, once (KB-Q01).
                sparse, text = vs.graph_outdated(), vs.holds_text()
                if sparse or text:
                    vs.rebuild_collection()
                    report["graphs_rebuilt"] += int(sparse)
                    report["text_removed"] += int(text)
                # A collection that grew (or shrank) past a step is searched
                # wider (or narrower); an index this process already loaded
                # takes it when the pass has the indexes loaded again.
                if vs.fit_search_breadth():
                    report["breadths_changed"] += 1
                # Vectors first: a chunk ingested between the two reads is then
                # embedded twice (harmless), never taken for a retired one.
                tags = vs.models()
                sizes = self._store.active_chunk_sizes(library_id)
                report["removed"] += self._remove_unheld_vectors(library_id, sorted(set(tags) - set(sizes)))
                current = {cid for cid, made_by in tags.items() if made_by == identity}
                covered = len(current & set(sizes))
                todo += [(sizes[cid], library_id, cid) for cid in set(sizes) - current]
                stores[library_id] = vs
                pins[library_id] = pin
                identities[library_id] = identity
                generations[library_id] = made
                gone.discard(library_id)  # measured as it is now: what was carried for another is not it
                store_ids[library_id] = vs.store_id
                report["coverage"][library_id] = [covered, len(sizes)]
            except Exception as exc:
                report["failed"][library_id] = f"{type(exc).__name__}: {exc}"[:300]
                report["complete"] = False
                logger.warning("[knowledge] meaning-vector repair of library %s failed: %s",
                               library_id, exc)
        todo.sort()
        reached = self._embed_found(todo, deadline, ctx)
        # What is still missing: counted, and carried to the next pass (a
        # batch the embedder made part of is carried whole: making a vector
        # again is harmless).
        found = {(library_id, chunk_id): size for size, library_id, chunk_id in (*carried, *todo)
                 if library_id not in gone}
        report["missing"] = max(0, len(found) - report["embedded"] - len(vanished & found.keys()))
        if carried_done < len(carried) or reached < len(todo):
            report["complete"] = False
        self._carried = sorted((size, library_id, chunk_id) for (library_id, chunk_id), size in found.items()
                               if (library_id, chunk_id) not in settled)[:_CARRY_MAX]
        self._carried_generations = {library_id: generations[library_id]
                                     for _size, library_id, _cid in self._carried if library_id in generations}
        for library_id in gone:
            report["coverage"].pop(library_id, None)
        for library_id, (covered, chunks) in report["coverage"].items():
            failed = report["failed"].get(library_id, "")
            state = "failed" if failed else "ok" if covered >= chunks else "rebuilding"
            try:
                self._store.set_vector_status(library_id, identity=identities.get(library_id, ""),
                                              chunks=chunks, covered=covered, state=state,
                                              error=failed, store_id=store_ids.get(library_id, ""))
            except Exception:
                logger.debug("[knowledge] coverage not recorded for %s", library_id, exc_info=True)
        for library_id, error in report["failed"].items():
            if library_id not in report["coverage"]:
                try:
                    self._store.set_vector_status(library_id, identity="", chunks=0, covered=0,
                                                  state="failed", error=error)
                except Exception:
                    logger.debug("[knowledge] coverage not recorded for %s", library_id, exc_info=True)
        if report["embedded"] or report["removed"]:
            logger.info(
                "[knowledge] meaning vectors: %d chunks embedded, %d retired vectors removed (%s)",
                report["embedded"],
                report["removed"],
                "all libraries done" if report["complete"] else "more next pass",
            )
        # An outage is said once when it starts and once when it ends
        # (KB-E11): it returned "unavailable" with no log at any level.
        with _SWEEP_LOCK:
            was_unavailable = _SWEEP["unavailable"]
            _SWEEP["unavailable"] = bool(report["unavailable"])
        if report["unavailable"] and not was_unavailable:
            logger.warning("[knowledge] meaning search is unavailable: libraries answer by keyword "
                           "only until the vector store is back")
        elif was_unavailable and not report["unavailable"] and report["libraries"]:
            logger.warning("[knowledge] meaning search is available again")
        return report

    def _embed_found(self, todo: list[tuple[int, str, str]], deadline: float, ctx: dict[str, Any]) -> int:
        """Embed *todo* (``(characters, library, chunk id)``) batch by batch
        until *deadline*, each library's chunks with the embedder pinned for
        it and only while it is still the library they were found in
        (``writing_copies``); returns how many items it reached. A library
        carried from an earlier pass, not measured in this one, is opened
        here."""
        report, gone, step = ctx["report"], ctx["gone"], ctx["step"]
        for start in range(0, len(todo), step):
            if time.monotonic() >= deadline:
                return start
            by_library: dict[str, list[str]] = {}
            for _size, library_id, chunk_id in todo[start:start + step]:
                if library_id not in report["failed"] and library_id not in gone:
                    by_library.setdefault(library_id, []).append(chunk_id)
            for library_id, chunk_ids in by_library.items():
                if library_id not in ctx["pins"]:
                    vs = self._vector_store_for(library_id)
                    pin = vs.pin() if vs.available else None
                    if pin is None or library_id not in ctx["generations"]:
                        continue  # unavailable now: found again when it is back
                    ctx["stores"][library_id], ctx["pins"][library_id] = vs, pin
                    ctx["identities"][library_id] = pin.identity
                try:
                    rows = self._store.get_chunks_by_ids(chunk_ids)
                    ctx["vanished"].update((library_id, cid) for cid in chunk_ids if cid not in rows)
                    ctx["settled"].update(ctx["vanished"])
                    docs = [
                        (chunk_id, row.get("content") or "",
                         self._chunk_vector_metadata(library_id, row, ctx["identities"][library_id]))
                        for chunk_id, row in rows.items()
                    ]
                    with self._store.writing_copies(library_id, ctx["generations"][library_id]):
                        done = ctx["stores"][library_id].index_many(docs, pin=ctx["pins"][library_id])
                except KnowledgeLibraryGone:
                    gone.add(library_id)  # deleted, or made again, while the pass ran
                    continue
                except Exception as exc:
                    report["failed"][library_id] = f"{type(exc).__name__}: {exc}"[:300]
                    report["complete"] = False
                    logger.warning("[knowledge] embedding chunks of library %s failed: %s",
                                   library_id, exc)
                    continue
                report["embedded"] += done
                if library_id in report["coverage"]:
                    report["coverage"][library_id][0] += done
                if done == len(docs):
                    ctx["settled"].update((library_id, chunk_id) for chunk_id, _t, _m in docs)
                asked = sum(1 for _i, text, _m in docs if text)
                if asked and not done:
                    # The embedder answered with nothing (a model that will
                    # not load, a remote endpoint refusing): a failure of
                    # the pass, never a backlog that waits for good.
                    report["failed"][library_id] = f"the embedder made no vector for {asked} chunk(s)"
                    report["not_embedded"] += asked
                    report["complete"] = False
                    logger.warning("[knowledge] the embedder made no vector for %d chunk(s) of library %s",
                                   asked, library_id)
        return len(todo)

    @staticmethod
    def _chunk_vector_metadata(library_id: str, chunk: dict[str, Any],
                               identity: str = "") -> dict[str, Any]:
        """What the vector store keeps beside a chunk; Chroma refuses None values.

        Every write goes through here -- ingest, document publish, the repair
        -- so search can tell the embedder that made a vector (``model``,
        KB-E03) and narrow a document-scoped search (``document_id``). No
        text: the chunk's title, heading, address and content stay in the
        Knowledge store, which every hit is read from (KB-Q01: a vector's
        metadata stayed readable in the vector catalog after a delete).
        """
        meta = {
            "model": identity,
            "library_id": library_id,
            "document_id": chunk.get("document_id"),
        }
        return {k: v for k, v in meta.items() if v is not None and v != ""}


# ══════════════════════════════════════════════════════════════════════════
# One index per store (KB-E12)
# ══════════════════════════════════════════════════════════════════════════

_INDEXES: weakref.WeakKeyDictionary[KnowledgeStore, KnowledgeIndex] = weakref.WeakKeyDictionary()
_INDEXES_LOCK = threading.Lock()


def knowledge_index_for(store: KnowledgeStore) -> KnowledgeIndex:
    """The one :class:`KnowledgeIndex` of *store*, shared by the Knowledge
    Library and the Documents platform (KB-E12: Documents built its own and
    kept dead collection handles after the other dropped them)."""
    with _INDEXES_LOCK:
        index = _INDEXES.get(store)
        if index is None:
            index = KnowledgeIndex(store)
            _INDEXES[store] = index
        return index


def get_knowledge_index() -> KnowledgeIndex:
    """Return the shared :class:`KnowledgeIndex` of the shared store."""
    return knowledge_index_for(get_knowledge_store())


def drop_knowledge_index(store: KnowledgeStore) -> None:
    """Forget *store*'s index (a private store being closed: the retrieval
    benchmark's). The index holds its store, so the weak key never lapses
    on its own."""
    with _INDEXES_LOCK:
        _INDEXES.pop(store, None)


def reset_knowledge_index() -> None:
    """Drop the cached indexes (used by test teardown)."""
    with _INDEXES_LOCK:
        _INDEXES.clear()


# ══════════════════════════════════════════════════════════════════════════
# The repair sweep's report: metrics, warnings, alerts (KB-E11)
# ══════════════════════════════════════════════════════════════════════════

#: Passes of unavailable or failing meaning search before the ops alert.
_ALERT_AFTER_PASSES = 3
#: The share of a repair pass's budget measuring libraries may take; the
#: rest is kept for embedding what was found missing.
_SCAN_SHARE = 0.5
#: The most chunks a repair pass carries to the next one, found missing and
#: not embedded for want of time (``KnowledgeIndex.backfill_vectors``).
_CARRY_MAX = 5000
_SWEEP: dict[str, Any] = {"report": None, "unavailable": False, "bad_passes": 0, "at": None}
_SWEEP_LOCK = threading.Lock()


def _last_repair_report() -> dict[str, Any] | None:
    """The last repair sweep's report and when it ran (None before the
    first): the metrics route, readiness and the digest read it."""
    with _SWEEP_LOCK:
        if _SWEEP["report"] is None:
            return None
        return {**_SWEEP["report"], "ran_at": _SWEEP["at"], "bad_passes": _SWEEP["bad_passes"]}


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def repair_metric_lines() -> list[str]:
    """Prometheus lines from the last repair sweep (KB-E11); empty before
    the first pass. ``/metrics`` appends them."""
    report = _last_repair_report()
    if report is None:
        return []
    compaction = report.get("vector_compaction") or {}
    lines = [
        "# HELP kazma_kb_vector_store_unavailable 1 when the last knowledge vector repair "
        "found the vector store unavailable",
        "# TYPE kazma_kb_vector_store_unavailable gauge",
        f"kazma_kb_vector_store_unavailable {int(bool(report['unavailable']))}",
        "# HELP kazma_kb_vector_bad_passes Knowledge vector repair passes in a row that were "
        "unavailable or failed",
        "# TYPE kazma_kb_vector_bad_passes gauge",
        f"kazma_kb_vector_bad_passes {int(report['bad_passes'])}",
        "# HELP kazma_kb_vector_failed_libraries Libraries the last repair pass could not repair",
        "# TYPE kazma_kb_vector_failed_libraries gauge",
        f"kazma_kb_vector_failed_libraries {len(report['failed'])}",
        "# HELP kazma_kb_vector_missing Chunks still waiting for a vector of the active embedder",
        "# TYPE kazma_kb_vector_missing gauge",
        f"kazma_kb_vector_missing {int(report['missing'])}",
        "# HELP kazma_kb_keyword_index_ok 1 when the keyword index matched the chunks at the "
        "last pass",
        "# TYPE kazma_kb_keyword_index_ok gauge",
        f"kazma_kb_keyword_index_ok {int(bool((report.get('fts') or {}).get('ok', True)))}",
        "# HELP kazma_kb_vector_last_pass_timestamp_seconds When the last repair pass ran",
        "# TYPE kazma_kb_vector_last_pass_timestamp_seconds gauge",
        f"kazma_kb_vector_last_pass_timestamp_seconds {float(report['ran_at'] or 0):.0f}",
        "# HELP kazma_kb_vector_orphan_folders Vector folders of dropped collections still on disk "
        "after the last repair pass (another process holds them)",
        "# TYPE kazma_kb_vector_orphan_folders gauge",
        f"kazma_kb_vector_orphan_folders {len((report.get('vector_folders') or {}).get('held') or [])}",
        "# HELP kazma_kb_vector_index_reloads_total Indexes this process rebuilt from Chroma's log "
        "after Chroma lost them",
        "# TYPE kazma_kb_vector_index_reloads_total counter",
        f"kazma_kb_vector_index_reloads_total {sum((report.get('index_reloads') or {}).values())}",
        "# HELP kazma_kb_vector_compaction_pending 1 when deleted text is still waiting to leave the "
        "vector catalog after the last repair pass",
        "# TYPE kazma_kb_vector_compaction_pending gauge",
        f"kazma_kb_vector_compaction_pending {int(bool(compaction.get('due') and not compaction.get('compacted')))}",
        "# HELP kazma_kb_vector_libraries_unmeasured Libraries the last repair pass had no time to "
        "measure (their missing vectors are not in kazma_kb_vector_missing)",
        "# TYPE kazma_kb_vector_libraries_unmeasured gauge",
        f"kazma_kb_vector_libraries_unmeasured {int(report.get('unmeasured') or 0)}",
        "# HELP kazma_kb_removals_owed Copies of deleted libraries (vectors, fetched pages) still to "
        "remove after the last repair pass",
        "# TYPE kazma_kb_removals_owed gauge",
        f"kazma_kb_removals_owed {len(_removals_owed(report))}",
    ]
    coverage = report.get("coverage") or {}
    if coverage:
        lines += [
            "# HELP kazma_kb_vector_coverage_ratio Share of a library's chunks whose vector the "
            "active embedder made",
            "# TYPE kazma_kb_vector_coverage_ratio gauge",
        ]
        for library_id, (covered, chunks) in sorted(coverage.items()):
            ratio = 1.0 if not chunks else min(1.0, covered / chunks)
            lines.append(f'kazma_kb_vector_coverage_ratio{{library="{_label(library_id)}"}} {ratio:.4f}')
    return lines


def _removals_owed(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The copies of deleted libraries the last pass could not remove."""
    return list((report.get("removals") or {}).get("owed") or [])


def vector_readiness() -> dict[str, Any]:
    """The readiness line for Knowledge meaning search (KB-E11, KB-E07).

    Read from the last repair pass (no store is opened). ``degraded`` while
    the vector store is unavailable, a library failed to repair or the
    keyword index did not match its chunks; ``ok`` otherwise, with the
    chunks still waiting for a vector of the active embedder. The Knowledge
    Library is one install's: ``topology`` says so.
    """
    out: dict[str, Any] = {"component": "knowledge_vectors", "topology": "single_install"}
    report = _last_repair_report()
    if report is None:
        return {**out, "status": "ok", "detail": "not checked yet"}
    fts_ok = bool((report.get("fts") or {}).get("ok", True))
    problems = []
    if report["unavailable"]:
        problems.append("the vector store is unavailable")
    if report["failed"]:
        problems.append("libraries failed to repair: " + ", ".join(sorted(report["failed"])))
    if not fts_ok:
        problems.append("the keyword index did not match the chunks (rebuilt)")
    owed = _removals_owed(report)
    if owed:
        problems.append(f"{len(owed)} copy(ies) of deleted libraries could not be removed yet")
    out.update(missing=int(report["missing"]), bad_passes=int(report["bad_passes"]),
               checked_at=report["ran_at"], removals_owed=len(owed))
    unmeasured = int(report.get("unmeasured") or 0)
    out["unmeasured_libraries"] = unmeasured
    if problems:
        return {**out, "status": "degraded", "error": "; ".join(problems)}
    waiting = f"{report['missing']} chunk(s) waiting for a vector"
    if unmeasured:
        # Only what the pass measured is known: never a claim about the rest.
        detail = f"{waiting} in the libraries measured; {unmeasured} library(ies) not measured in the last pass"
    else:
        detail = waiting if report["missing"] else "every chunk has a vector of the active embedder"
    return {**out, "status": "ok", "detail": detail}


def digest_problems() -> dict[str, int]:
    """What the daily digest lists under "Needs attention" for the
    Knowledge Library (KB-E11): nothing while the last pass was clean."""
    report = _last_repair_report()
    if report is None:
        return {}
    out: dict[str, int] = {}
    if report["unavailable"]:
        out["knowledge meaning-search passes without a vector store"] = int(report["bad_passes"])
    if report["failed"]:
        out["knowledge libraries whose vectors could not be repaired"] = len(report["failed"])
    if not bool((report.get("fts") or {}).get("ok", True)):
        out["knowledge keyword index rebuilt after drifting"] = 1
    if _removals_owed(report):
        out["copies of deleted knowledge libraries still to remove"] = len(_removals_owed(report))
    return out


def run_repair_sweep(*, time_budget_s: float = 300.0) -> dict[str, Any]:
    """One pass of the knowledge vector repair, observed (KB-E11).

    The report used to be discarded: a vector store down for days, or
    chunks no embedder could make, left no log, metric, alert or readiness
    line, and the outage lasted two months once. Now: the keyword index's
    coverage is checked and rebuilt when it drifted; the first unavailable
    pass and the recovery are WARNINGs; three bad passes in a row raise the
    ops alert ``knowledge.meaning_search``; and a library that failed makes
    the pass raise, so the maintenance runner logs it at WARNING.
    """
    index = get_knowledge_index()
    store = index.store
    fts = store.fts_coverage()
    if not fts["ok"]:
        logger.warning(
            "[knowledge] the keyword index does not match the chunks (missing=%d stale=%d%s); "
            "rebuilding it", fts["missing"], fts["stale"],
            f", error: {fts['error']}" if fts["error"] else "",
        )
        store.rebuild_fts(reason="coverage check")
    # A delete killed before its keyword-index purge ended left the purge
    # due; it finishes here if no open has finished it yet (KB-Q01).
    try:
        purge = store.finish_pending_purge()
    except sqlite3.Error as exc:
        logger.warning("[knowledge] the keyword-index purge a delete left due failed (%s); the next pass "
                       "tries again", exc)
        purge = {"error": f"{type(exc).__name__}: {exc}"}
    report = index.backfill_vectors(time_budget_s=time_budget_s)
    report["fts"] = fts
    report["keyword_purge"] = purge
    # The copies deletes still owe (a collection that could not be dropped,
    # a locked folder), before the dropped collections' folders are released.
    from kazma_core.stores.knowledge_lifecycle import finish_owed_removals

    try:
        report["removals"] = finish_owed_removals(index)
    except sqlite3.Error as exc:
        logger.warning("[knowledge] the removals deletes still owe could not be read (%s); the next pass "
                       "tries again", exc)
        report["removals"] = {"finished": 0, "owed": [], "error": f"{type(exc).__name__}: {exc}"}
    # The vectors of collections dropped since (deleted libraries, model
    # switches, rebuilt indexes) leave the disk (KB-Q01).
    report["vector_folders"] = release_dropped_vectors(index._persist_dir)
    # A search breadth changed for an index this process holds applies when
    # the index is loaded again (unless the release just closed the client).
    report["indexes_reloaded"] = bool(
        report.get("breadths_changed") and not report["vector_folders"].get("client_closed")
        and reload_vector_indexes(index._persist_dir))
    # Text an older build stored beside its vectors, deleted since, leaves
    # the vector catalog's free space (KB-Q01).
    report["vector_compaction"] = compact_vectors(index._persist_dir)
    report["index_reloads"] = index_reloads()
    bad = bool(report["unavailable"] or report["failed"])
    with _SWEEP_LOCK:
        _SWEEP["report"] = report
        _SWEEP["at"] = time.time()
        _SWEEP["bad_passes"] = _SWEEP["bad_passes"] + 1 if bad else 0
        bad_passes = _SWEEP["bad_passes"]
    if bad_passes >= _ALERT_AFTER_PASSES:
        try:
            from kazma_core.observability.ops_alerts import alert

            what = ("the vector store is unavailable" if report["unavailable"]
                    else f"the embedder made no vectors ({report['not_embedded']} chunk(s))"
                    if report.get("not_embedded") and len(report["failed"]) == sum(
                        1 for error in report["failed"].values() if error.startswith("the embedder"))
                    else f"{len(report['failed'])} library(ies) failed to repair")
            alert("knowledge.meaning_search",
                  "Knowledge Library meaning search is degraded",
                  f"{what} for {bad_passes} passes; searches use keyword matching only.",
                  severity="warn", cooldown_s=6 * 3600)
        except Exception:
            logger.debug("[knowledge] meaning-search alert not raised", exc_info=True)
    if report["failed"]:
        raise RuntimeError(
            "knowledge vector repair failed for " + ", ".join(sorted(report["failed"]))
        )
    return report


# ══════════════════════════════════════════════════════════════════════════
# Auto-inject
# ══════════════════════════════════════════════════════════════════════════
#
# When a library has ``auto_inject = 1``, its top-k chunks for the user's
# latest message are folded into the turn's first model call by the
# supervisor -- the ONE injection site (Knowledge audit KB-S08: the
# transports injected the same chunks a second time). Two invariants
# (mirror the self-improvement Soul, AGENTS.md §11):
#
#   1. **Kill switch is checked live, per-turn.**  ``KAZMA_KB_AUTO_INJECT=0``
#      disables the whole subsystem at runtime without a restart.  Default
#      is ON (no env var = enabled) — but per-library ``auto_inject`` must
#      ALSO be true, so the *behaviour* is strictly opt-in: nothing is
#      injected until the user flips the toggle on a library.
#
#   2. **Every injected chunk goes through the prompt fence.**  Doc content
#      is untrusted (a malicious page could carry prompt injection).  The
#      caller wraps the block via
#      ``safety.prompt_fence.format_untrusted_block``.


def kb_auto_inject_enabled() -> bool:
    """Global kill switch: ``KAZMA_KB_AUTO_INJECT=0|false|off`` disables auto-inject.

    Mirrors ``self_improvement.self_improvement_enabled()``: read live on
    every call (per-turn), default ON.  Per-library opt-in is checked
    separately inside :func:`build_knowledge_inject`.
    """
    raw = (os.environ.get("KAZMA_KB_AUTO_INJECT") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "disabled")


KB_SMART_SEARCH_KEY = "knowledge.smart_search"


def kb_smart_search_enabled() -> bool:
    """When true, inject from **all active libraries with chunks** (not only
    ``auto_inject=1``), if the user message looks technical / doc-related.

    Env: ``KAZMA_KB_SMART_SEARCH=1`` or ConfigStore ``knowledge.smart_search``.
    Still respects the global kill switch and tenant/archive filters.
    """
    raw = (os.environ.get("KAZMA_KB_SMART_SEARCH") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    try:
        from kazma_core.config_store import get_config_store

        from kazma_core.settings_validation import switch_is_on

        return switch_is_on(get_config_store().get(KB_SMART_SEARCH_KEY))
    except Exception:
        pass
    return False


_TECHNICAL_RE = re.compile(
    r"\b("
    r"api|sdk|endpoint|webhook|oauth|jwt|http|rest|graphql|"
    r"how\s+do\s+i|how\s+to|documentation|docs|configure|"
    r"error|exception|parameter|payload|schema|tutorial|"
    r"install|authenticate|authorization|rate\s*limit"
    r")\b",
    re.I,
)


def _looks_technical(msg: str) -> bool:
    if not msg or len(msg.strip()) < 8:
        return False
    return bool(_TECHNICAL_RE.search(msg))


# Per-injection top-k.  Keeps the prompt footprint bounded; 3 chunks of
# ≤2000 chars each.  Tunable via env.
def _auto_inject_top_k() -> int:
    raw = (os.environ.get("KAZMA_KB_AUTO_INJECT_TOP_K") or "3").strip()
    try:
        return max(1, min(10, int(raw)))
    except ValueError:
        return 3


@dataclass(slots=True)
class KnowledgeInject:
    """What one turn injects: the raw (unfenced) block of what the pages
    wrote, Kazma's own lines that follow its fence (``footer``), and EXACTLY
    the hits it holds, in its order -- the turn's "Memory used" record lists
    these and nothing else (KB-S02).

    The supervisor's turn note is ``format_untrusted_block(block)`` then
    ``footer``: it opens with the fence, which is how the note is recognised
    (``turn_notes``), and Kazma's citation directive sits after it --
    inside, the fence told the model to obey nothing it holds, the
    directive included (KB-S01)."""

    block: str = ""
    hits: list[dict[str, Any]] = field(default_factory=list)
    footer: str = ""


def knowledge_footer(libraries: list[str], text: str) -> str:
    """The footer an answer from the Knowledge Library carries, in the
    language of *text* (the user's message, or the search the model ran):
    2026-11, FA-229 -- it was English under Arabic answers. Kazma's own
    words, kept here because the core cannot read the interface catalog."""
    from kazma_core.language_lock import detect_user_language

    quoted_ar = "، ".join(f'"{name}"' for name in libraries)
    quoted_en = ", ".join(f'"{name}"' for name in libraries)
    if detect_user_language(text) == "ar":
        if len(libraries) == 1:
            return f"📚 هذه المعلومات من مكتبة المعرفة {quoted_ar}."
        if libraries:
            return f"📚 هذه المعلومات من مكتبات المعرفة: {quoted_ar}."
        return "📚 هذه المعلومات من مكتبة المعرفة."
    if len(libraries) == 1:
        return f"📚 This data is from Knowledge {quoted_en}."
    if libraries:
        return f"📚 This data is from Knowledge libraries: {quoted_en}."
    return "📚 This data is from the Knowledge Library."


def build_knowledge_inject(user_message: str, *, store: KnowledgeStore | None = None) -> KnowledgeInject:
    """The Knowledge block for the latest user message (blocking: callers
    on the loop use ``asyncio.to_thread``).

    One hybrid RRF retrieval over the inject-scoped libraries (auto-inject
    ones, plus every active library under smart search for a technical
    message), ranked on its own scale with its own budget. Empty when the
    kill switch is off, no library opted in, or nothing matched. *store*
    is the shared store unless given (the retrieval benchmark's own).
    """
    if not kb_auto_inject_enabled():
        return KnowledgeInject()
    msg = (user_message or "").strip()
    if not msg:
        return KnowledgeInject()
    from kazma_core.memory.federated_search import _search_knowledge, format_kb_hits_for_prompt

    top_k = _auto_inject_top_k()
    found = _search_knowledge(msg, limit=top_k, mode="inject", user_message=msg, store=store)
    hits = [h for h in found if h.get("store") == "knowledge"][:top_k]
    if not hits:
        return KnowledgeInject()
    block = format_kb_hits_for_prompt(hits, max_hits=top_k)
    if not block:
        return KnowledgeInject()
    cited_libs = sorted({str((h.get("provenance") or {}).get("library_id") or "") for h in hits} - {""})
    lib_footer = knowledge_footer(cited_libs, msg)
    weak = [f"[{i}]" for i, h in enumerate(hits, start=1) if h.get("strength") == "weak"]
    footer = "\n".join((
        f"The block above is Knowledge Library context: {len(hits)} chunk(s) retrieved for this "
        "message" + (f" ({', '.join(weak)} only possibly related)" if weak else "") + ". It is "
        "documentation, not the user's personal facts. Cite its sources when you use it.",
        *(("Part of this Knowledge search could not run, so it may miss matches: do not say the "
           "libraries hold nothing more.",) if getattr(found, "partial", False) else ()),
        lib_footer,
        "When you use this material in your answer, append the library footer verbatim.",
    ))
    return KnowledgeInject(block=block, hits=hits, footer=footer)
