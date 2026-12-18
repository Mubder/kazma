"""Knowledge Library Store — SQLite-backed library + chunk persistence.

A "Knowledge Library" is a named, managed corpus of ingested documentation
(e.g. the Meta WhatsApp Cloud API docs).  Pages are fetched once, split into
hierarchy-aware chunks (see :mod:`knowledge_chunker`), and indexed for
retrieval.  This store holds the **source of truth**: full chunk content +
provenance metadata + a tokenized FTS5 copy.  Vector embeddings live in a
per-library ChromaDB collection (see :mod:`knowledge_index`); SQLite is the
durable backing store that survives ChromaDB unavailability.

The store is deliberately **decoupled** from chat memory:

- It has its own database file, ``knowledge.db`` in the data dir
  (Knowledge audit KB-E10, 2026-10-14). It used to share ``settings.db``
  with the settings store, and its 1 GiB ceiling measured that whole file:
  settings writes it did not control could grow the file past the ceiling,
  and then no Knowledge read or write could open at all. An older
  install's tables are moved here once, on the first open
  (:func:`_move_legacy_tables`).
- It never touches chat memory, and chat memory never copies it.
- A web page's chunks are keyed by library, page and POSITION
  (``"{library_id}:{url_digest}:{chunk_index}:{content_hash[:16]}"``,
  KB-E05): two identical sections on one page are two chunks.

Writes
------
- A web page is published in ONE transaction (:meth:`publish_page`,
  KB-E02): the old version or the new one, never a mix, and a failure
  raises to the caller -- it is never counted as an unchanged chunk.
- The FTS index is keyed by the chunk's rowid (KB-E06): a chunk's index
  row is written and deleted by rowid, so a write costs the same whatever
  the size of the other libraries. ``chunk_id`` stays in the index for the
  search join.
- Every connection gets every pragma, foreign keys included (KB-E13), and
  :meth:`close` holds the store lock like every statement does.

Concurrency model
-----------------
- WAL + ``busy_timeout=5000`` identical to ConfigStore / BookmarkStore.
- The process-wide singleton :func:`get_knowledge_store` ensures all
  components share one connection and one ``threading.Lock``.
- Multi-row mutations use explicit ``BEGIN`` / ``COMMIT`` transactions
  with ``ROLLBACK`` on failure; a read snapshot ends with ``ROLLBACK``,
  never a ``COMMIT``. A rollback that cannot be confirmed closes the shared
  connection, and the next call opens another (``_rollback_or_discard``):
  no failed step leaves a transaction open behind it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import EllipsisType
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.db.fts5_purge import drop_deleted_rows
from kazma_core.db.sqlite_columns import later_column

__all__ = [
    "KB_FOLD_VERSION",
    "CopiesBeingRemoved",
    "CopiesHeld",
    "CopiesMoved",
    "DocumentHeld",
    "HeldPage",
    "KnowledgeKeywordSearchFailed",
    "KnowledgeLibraryClosing",
    "KnowledgeLibraryGone",
    "KnowledgeLibraryLimit",
    "KnowledgeLibraryNotInTenant",
    "KnowledgeStorageFull",
    "KnowledgeStore",
    "KnowledgeUrlRefused",
    "REMOVAL_COPIES",
    "get_knowledge_store",
    "KnowledgeSpaceFull",
    "KnowledgeSpaceLibraryLimit",
    "library_ceiling",
    "library_name_part",
    "library_of_space",
    "reset_knowledge_store",
    "validate_web_url",
]

logger = logging.getLogger(__name__)


_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

#: The longest library id: it becomes a Chroma collection name
#: (``kazma_kb_<id>``, at most 63 characters) and a URL path segment. A
#: longer id made the library keyword-only without a word (KB-S13).
MAX_LIBRARY_ID = 48
#: The longest name and description a library keeps (KB-S13).
MAX_LIBRARY_TEXT = 500
#: The longest seed or page URL (KB-S13).
MAX_URL = 2048


class KnowledgeUrlRefused(ValueError):
    """A seed or page URL that is not an absolute http(s) URL (KB-S09)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        #: Kazma's sentence, which the page shows (errors.refusal_message).
        self.message = message


class KnowledgeLibraryGone(LookupError):
    """The library a write names does not exist (deleted while a crawl ran)."""


class KnowledgeLibraryClosing(KnowledgeLibraryGone):
    """A delete is taking the library's documents out: a document published
    into it now would be missed by what the delete read, its chunks removed
    with the library and its Documents record left behind. Refused before
    anything is written (:meth:`KnowledgeStore.closed_to_documents`)."""


class KnowledgeLibraryNotInTenant(KnowledgeLibraryGone, PermissionError):
    """No library of this id in the tenant a document write names: deleted
    -- a library delete overtook the publication or the unindex after it
    checked -- or another tenant's, which reads exactly like none (FA-234).
    A :class:`PermissionError` as it always was, and a
    :class:`KnowledgeLibraryGone`, so the Documents platform says the
    library is gone (``library_not_found``) rather than that the document
    may not be read (the eighth re-check's interleaved sessions)."""


class CopiesMoved(RuntimeError):
    """A removal's decision no longer stands: the library of its id was made
    again or deleted, or its copies were written, since the remover read it
    (:meth:`CopiesHeld.removing`). Nothing was removed; the next pass decides
    again, and the removal stays owed until then."""


class CopiesBeingRemoved(KnowledgeLibraryGone):
    """A library's copies are written, or the library is made again, on the
    thread that is removing them right now (inside
    :meth:`CopiesHeld.removing`, reached through the reentrant copies lock):
    refused before anything is written, so the removal never takes what was
    written (recheck 3, K1/N1)."""


class HeldPage(NamedTuple):
    """A web page a library holds, as a refresh weighs asking the site for
    it again (``KnowledgeStore.web_pages_due``)."""

    url: str
    #: When a crawl last asked the site for it (or stored it), ISO time.
    asked_at: str
    #: A 404 is recorded and waits for a later crawl to confirm it.
    waiting: bool
    #: ... and a crawl now can: the first 404 is old enough.
    due: bool


class DocumentHeld(NamedTuple):
    """What a library holds for one document (:meth:`KnowledgeStore.document_state`),
    read in one snapshot."""

    #: The library of the id in the document's tenant (its ``created_at``); None: none.
    generation: str | None
    #: The searchable rows: their chunk ids, versions, publications and order.
    searchable: frozenset[str]
    versions: frozenset[str]
    publications: frozenset[str]
    sequences: frozenset[int]
    #: The latest unindex of the document the library knows (0: none known).
    withdrawn: int
    #: ``(version, publication)`` of every tombstone.
    tombstones: frozenset[tuple[str, str]]
    #: The highest order any row of the document holds (0: none).
    top: int

    @property
    def sequence(self) -> int:
        """The searchable publication's order (0: unknown, or more than one)."""
        return max(self.sequences, default=0) if len(self.sequences) == 1 else 0


class KnowledgeKeywordSearchFailed(RuntimeError):
    """The keyword index could not answer a search: missing, locked or
    corrupt. A failure, never "nothing matched" -- the caller decides what
    the search can still say (``KnowledgeIndex`` answers from meaning search
    alone and says the answer is partial, or says the search is
    unavailable)."""


class KnowledgeStorageFull(RuntimeError):
    """The Knowledge database reached its quota (KB-E10)."""


class KnowledgeSpaceFull(KnowledgeStorageFull):
    """A space's libraries hold their share of the Knowledge Library
    (:data:`_SPACE_QUOTA_BYTES`, Spaces S1-13): new work in that space is
    refused, other spaces go on. A kind of :class:`KnowledgeStorageFull`, so
    every surface that refuses at the quota refuses here too."""


class KnowledgeLibraryLimit(KnowledgeStorageFull):
    """The install holds as many libraries as it may (KB-Q01): a new one is
    refused. A kind of :class:`KnowledgeStorageFull`, so every surface that
    refuses new work at the quota refuses a new library here too; the Web
    API names it ``kb_library_limit``."""

    def __init__(self, ceiling: int) -> None:
        self.ceiling = ceiling
        super().__init__(
            f"The Knowledge Library holds its limit of {ceiling} libraries; delete a library you "
            "no longer need to add another."
        )


class KnowledgeSpaceLibraryLimit(KnowledgeLibraryLimit):
    """A space holds as many libraries as its own limit allows (Spaces
    S2-08's ``libraries``, ``spaces.space_limits.library_limit``; the
    many-spaces soak S4-09): a new one in that space is refused, and every
    other space goes on. The install's ceiling (:class:`KnowledgeLibraryLimit`)
    still bounds them all. A kind of it, so every surface that refuses a
    library at the ceiling refuses here too; the Web API names it
    ``kb_space_library_limit``. ``ceiling`` is the space's limit."""

    def __init__(self, limit: int) -> None:
        KnowledgeStorageFull.__init__(
            self,
            f"This space holds as many Knowledge libraries as its limit allows ({limit}); delete a "
            "library it no longer needs, or ask the admin to raise the limit (Settings → People).",
        )
        self.ceiling = limit


def library_ceiling() -> int:
    """The most libraries an install may hold. Each library is one vector
    collection whose index stays loaded once used, and Chroma's index pool
    is sized so that every shard of it holds that many
    (:func:`kazma_core.memory.chroma_local.library_ceiling`): past it, two
    libraries in one shard would evict each other's index and a search
    could miss what was added since the index was last written."""
    from kazma_core.memory.chroma_local import library_ceiling as ceiling

    return ceiling()


def _slugify_library_id(raw: str) -> str:
    """Normalize a user-provided library ID into a ChromaDB-safe slug.

    Library IDs become ChromaDB collection names (``kazma_kb_<id>``) and
    URL path segments, so they must be ``[a-z0-9_-]`` only and at most
    :data:`MAX_LIBRARY_ID` characters.  Without this, a user entering
    ``"Meta WhatsApp Documentations 2"`` gets a fragile ID that breaks
    collection creation and URL-encodes to ``%20`` in routes.

    Examples:
      ``"Meta WhatsApp Documentations 2"`` → ``"meta_whatsapp_documentations_2"``
      ``"ShipX-API"``                       → ``"shipx-api"``
      ``"  foo / bar!!"``                   → ``"foo_bar"``
    """
    s = (raw or "").strip().lower()
    s = _SLUG_RE.sub("_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    s = s[:MAX_LIBRARY_ID].strip("_-")
    return s or "library"


#: Between a library's slug and its space's mark (Spaces S1-13). A slug never
#: holds it (``_slugify_library_id`` turns it into ``_``), so no name anyone
#: types can be another space's library.
_SPACE_MARK = "."
_SPACE_SUFFIX_CHARS = 8


def _space_suffix(space_id: str) -> str:
    import hashlib

    return hashlib.sha256(space_id.encode("utf-8")).hexdigest()[:_SPACE_SUFFIX_CHARS]


def _library_id_in_space(raw: str, space_id: str) -> str:
    """The id of the library *raw* names in *space_id* (Spaces S1-13).

    A library's id is its Chroma collection's name and a path segment, one
    namespace for the install. The owner's space keeps the slug it always
    had. Every other space's libraries carry the space: ``<slug>.<8 hex>``.
    An id the space already holds (as its listing gives it back) names
    itself; any other text -- the owner's slug, another space's id -- is a
    name, slugified and marked for this space, so it never reaches another
    space's library. Without it, a crawl into "docs" from a second space
    wrote into the first space's "docs".
    """
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    text = (raw or "").strip()
    if space_id == OWNER_SPACE_ID:
        return _slugify_library_id(text)
    suffix = _space_suffix(space_id)
    mark = _SPACE_MARK + suffix
    base = text[: -len(mark)] if text.endswith(mark) else text
    slug = _slugify_library_id(base)[: MAX_LIBRARY_ID - len(mark)].strip("_-") or "library"
    return slug + mark


def library_name_part(library_id: str) -> str:
    """*library_id* as part of a name the install builds from it: its Chroma
    collection (``kazma_kb_<part>``) and its fetched-pages folder
    (``knowledge_provenance/<part>``). The one rule for both (Spaces S1-13
    review).

    Letters, digits, ``-``, ``_`` and the space mark ``.`` stay; anything
    else becomes ``_``. Turned into ``_``, the mark made a space's
    "docs.ab12cd34" and an owner's library named "docs.ab12cd34" (whose id
    is ``docs_ab12cd34``) one folder: deleting the owner's library deleted
    the other space's pages. An id holds no other character (a slug, plus
    the mark and hex), so every name from before is unchanged. A part made
    of dots alone (never an id) is ``library``: it must not name a folder
    above its own.
    """
    part = "".join(c if c.isalnum() or c in "-_" + _SPACE_MARK else "_" for c in str(library_id))
    part = part[:80]
    return part if part.strip(_SPACE_MARK) else "library"


def library_of_space(library_id: str, space_id: str | None) -> bool:
    """Whether the library *library_id* (or the folder named by it,
    :func:`library_name_part`) is *space_id*'s, by the space mark its id
    carries (:func:`_library_id_in_space`): the owner's space has none, every
    other space its own. Never a space's when *space_id* is none. Pure."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    if not space_id:
        return False
    text = str(library_id or "")
    if space_id == OWNER_SPACE_ID:
        return _SPACE_MARK not in text
    return text.endswith(_SPACE_MARK + _space_suffix(space_id))


def validate_web_url(url: str, *, allow_empty: bool = False) -> str:
    """*url* stripped, when it is an absolute http(s) URL; else
    :class:`KnowledgeUrlRefused`.

    The one rule for every URL the Knowledge Library stores -- a library's
    seed and a web page's source (KB-S09): a ``javascript:`` seed was
    stored as given and the page rendered it as a link. Control characters
    and whitespace inside the URL are refused too (a browser drops them,
    which is how ``java\\tscript:`` passes a naive check).
    """
    value = (url or "").strip()
    if not value:
        if allow_empty:
            return ""
        raise KnowledgeUrlRefused("A URL is required.")
    if len(value) > MAX_URL:
        raise KnowledgeUrlRefused(f"The URL is longer than {MAX_URL} characters.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise KnowledgeUrlRefused("The URL contains spaces or control characters.")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise KnowledgeUrlRefused("The URL could not be read.") from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise KnowledgeUrlRefused("Only http and https URLs can be stored.")
    return value


def _default_db() -> str:
    """The Knowledge Library's own file, ``knowledge.db`` in the data dir.

    Resolved lazily, not at import: ``data_dir()`` reads the environment, and
    binding it at module import would freeze whatever was set when the first
    importer happened to load this module.
    """
    from kazma_core.paths import knowledge_db

    return knowledge_db()


_SCHEMA = """\
CREATE TABLE IF NOT EXISTS knowledge_libraries (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    seed_url    TEXT NOT NULL DEFAULT '',
    auto_inject INTEGER NOT NULL DEFAULT 0,
    archived    INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id             TEXT PRIMARY KEY,
    library_id     TEXT NOT NULL,
    source_url     TEXT NOT NULL,
    document_title TEXT NOT NULL DEFAULT '',
    section_header TEXT NOT NULL DEFAULT '',
    chunk_index    INTEGER NOT NULL,
    content_hash   TEXT NOT NULL,
    has_code       INTEGER NOT NULL DEFAULT 0,
    char_count     INTEGER NOT NULL DEFAULT 0,
    content        TEXT NOT NULL,
    metadata_json  TEXT NOT NULL DEFAULT '{}',
    document_id    TEXT,
    version_id     TEXT,
    source_sha256  TEXT,
    active         INTEGER NOT NULL DEFAULT 1,
    tombstoned     INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    FOREIGN KEY (library_id) REFERENCES knowledge_libraries(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_kc_library ON knowledge_chunks(library_id);
CREATE INDEX IF NOT EXISTS idx_kc_hash ON knowledge_chunks(content_hash);
CREATE UNIQUE INDEX IF NOT EXISTS idx_kc_lib_src_idx
    ON knowledge_chunks(library_id, source_url, chunk_index);
CREATE TABLE IF NOT EXISTS knowledge_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_vector_status (
    library_id  TEXT PRIMARY KEY,
    identity    TEXT NOT NULL DEFAULT '',
    chunks      INTEGER NOT NULL DEFAULT 0,
    covered     INTEGER NOT NULL DEFAULT 0,
    state       TEXT NOT NULL DEFAULT 'unknown',
    error       TEXT NOT NULL DEFAULT '',
    checked_at  TEXT NOT NULL,
    store_id    TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS knowledge_removals_due (
    library_id  TEXT NOT NULL,
    copy        TEXT NOT NULL,
    generation  TEXT NOT NULL DEFAULT '',
    since       TEXT NOT NULL,
    crawl_jobs  TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (library_id, copy)
);
CREATE TABLE IF NOT EXISTS knowledge_pages_gone (
    library_id  TEXT NOT NULL,
    source_url  TEXT NOT NULL,
    gone_since  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    last_http   INTEGER NOT NULL DEFAULT 0,
    sightings   INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (library_id, source_url),
    FOREIGN KEY (library_id) REFERENCES knowledge_libraries(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS knowledge_library_closures (
    token       TEXT PRIMARY KEY,
    library_id  TEXT NOT NULL,
    generation  TEXT NOT NULL,
    holder      TEXT NOT NULL,
    since       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_klc_library ON knowledge_library_closures(library_id, generation);
"""

# The FTS index is derived data and is rebuilt in place by
# ``_ensure_fts_layout``; keeping its DDL in one constant means the rebuild
# and the initial create can never drift apart. Its rowid is the chunk's
# rowid (KB-E06): ``chunk_id`` and ``library_id`` are UNINDEXED columns, so
# a delete by them scanned the whole index -- every chunk write paid for
# every library's chunks.
_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
    content,
    folded,
    library_id  UNINDEXED,
    source_url  UNINDEXED,
    chunk_id    UNINDEXED,
    tokenize = "unicode61 remove_diacritics 2"
);
"""

#: The FTS layout this code writes: rows keyed by the chunk's rowid.
_FTS_LAYOUT = "rowid-1"

#: The version of :func:`kazma_core.documents.arabic.fold_for_search` the
#: index's ``folded`` column was made with. A change to the fold that is not
#: matched by a new version here leaves index-time and query-time folding
#: different -- Arabic keyword search then misses silently (KB-E11).
#: ``tests/test_knowledge_store_hardening.py`` holds the fold's output on a
#: fixed sample to this number: change one, change the other.
#: 2 (2026-11-16): the fold runs to a fixed point (a mark after a removed
#: tatweel composed only on a second fold).
KB_FOLD_VERSION = 2

_SCHEMA += _FTS_SCHEMA

#: Rows deleted per transaction when a library is deleted (KB-E06): the
#: store lock is released between batches, so searches never wait for a
#: whole library.
_DELETE_BATCH = 500

#: Pages of the keyword index rewritten per transaction when a delete's
#: words are purged from it (:meth:`KnowledgeStore.purge_search_index`): the
#: store lock is released between steps.
_PURGE_STEP_PAGES = 1000

#: ``knowledge_meta`` key of the keyword-index purge a delete owes (KB-Q01):
#: written in the same transaction as the rows it deletes, cleared by the
#: purge that took their words out, so a process killed in between leaves
#: the purge to the next open or maintenance pass. Its value counts the
#: deleting transactions, so a purge never clears a later delete's mark.
_PURGE_DUE_KEY = "keyword_purge_due"

#: The keyword index's FTS5 table.
_FTS_TABLE = "knowledge_chunks_fts"

#: A page the site removed leaves its library (2026-11-13). Absence from
#: discovery is never evidence (KB-S14): only the site's own answer for the
#: page is. HTTP 410 ("gone for good") retires the page at once; a 404 is
#: recorded (``knowledge_pages_gone``) and retires the page when a later
#: crawl finds it missing again at least this long after the first -- a
#: deploy that 404s for a few minutes, or Refresh pressed twice, takes no
#: page out. A page stored again clears its record.
_GONE_CONFIRM_S = 3600
#: The statuses that say a page is no longer on the site.
_GONE_AT_ONCE = frozenset({410})

#: The copies of a library kept outside knowledge.db (KB-E08): its meaning
#: vectors, fetched pages and saved crawls. A delete records each as owed in
#: ``knowledge_removals_due`` before anything is removed, and clears it only
#: once that copy is confirmed gone; the repair sweep retries what is left
#: (``knowledge_lifecycle.finish_owed_removals``). A delete whose collection
#: could not be dropped or whose folder was locked used to answer "deleted"
#: and leave the copy for good: no library id was left to repair it by.
REMOVAL_COPIES = ("vectors", "fetched_pages", "crawl_jobs")

#: The locks a library's copies outside knowledge.db are written and removed
#: under, one per name the copies are kept by (``library_name_part``; striped,
#: so bounded whatever the number of libraries; reentrant, so a removal may
#: call another under the lock it holds). A library deleted and made again
#: under its id is another generation, and both write the same collection
#: and folder: a repair that decided "no library, drop it" and dropped after
#: a new library had written there erased the new library's vectors and
#: pages. Under the lock, every writer and remover reads which library
#: exists at the moment it acts (:meth:`KnowledgeStore.copies`).
_COPIES_LOCKS = tuple(threading.RLock() for _ in range(64))


def copies_lock(library_id: str) -> Any:
    """The lock *library_id*'s meaning vectors and fetched pages are
    written and removed under (:data:`_COPIES_LOCKS`)."""
    digest = zlib.crc32(library_name_part(library_id).encode("utf-8"))
    return _COPIES_LOCKS[digest % len(_COPIES_LOCKS)]


#: The closures to new documents a delete in this process holds open
#: (:meth:`KnowledgeStore.closed_to_documents`), by token: added before its
#: row is written and dropped after the row is removed. The rule is the row
#: (``knowledge_library_closures``), for every process; this says only
#: whether a row naming this process is still held, so one whose removal
#: failed is cleared (:func:`_closure_left_behind`) without a restart.
_CLOSURES_HELD: set[str] = set()
_CLOSURES_LOCK = threading.Lock()


def _closure_left_behind(token: str, holder: str) -> bool:
    """Whether the delete that wrote a closure is provably over -- the one
    answer documents intakes use too (``documents.admission.provably_over``):
    never while a delete here holds it, whatever its record reads; its
    process gone (the same install and host, the process ended or its pid
    now a process whose start can be read and differs); or this process with
    no delete here holding it (its removal failed). A holder that cannot be
    proven gone (another host or install, a process or a recorded start that
    cannot be read) keeps the library closed: a library whose delete may
    still be running is never opened; that library's next delete clears it."""
    from kazma_core.documents.admission import provably_over

    with _CLOSURES_LOCK:
        held = token in _CLOSURES_HELD
    return provably_over(holder, held=held)


#: The holds of the copies locks this thread has open, innermost last
#: (:class:`CopiesHeld`): the lock is reentrant, so only this thread can
#: write a library's copies, or make the library again, inside one.
_HOLDS = threading.local()


def _open_holds() -> list[CopiesHeld]:
    holds = getattr(_HOLDS, "open", None)
    if holds is None:
        holds = _HOLDS.open = []
    return holds


def copies_written(library_id: str) -> None:
    """*library_id*'s copies are about to be written, or the library made
    again, on this thread: called before the write. Every hold of its copies
    this thread has open is moved (:meth:`CopiesHeld.still`): a remover that
    held the lock and decided, then reached a writer through the reentrant
    lock -- a callback, a hook, a nested publication -- would remove what
    that writer just wrote (recheck 2, N1). A hold removing right now
    (:meth:`CopiesHeld.removing`) refuses the write instead
    (:class:`CopiesBeingRemoved`): its last check is behind it, so only a
    write that never happens is safe from it."""
    part = library_name_part(library_id)
    for held in _open_holds():
        if held.part == part and held.acting:
            raise CopiesBeingRemoved(f"the copies of knowledge library {library_id!r} are being removed "
                                     f"on this thread; nothing was written")
    for held in _open_holds():
        if held.part == part:
            held.moved = True


class CopiesHeld:
    """One hold of a library's copies lock (:meth:`KnowledgeStore.copies`):
    the library of its id as the hold began (:attr:`generation`, None: none
    exists) -- what a remover decides by -- and whether that decision still
    stands at the moment of each removal (:meth:`removing`)."""

    __slots__ = ("acting", "generation", "library_id", "moved", "part", "_store")

    def __init__(self, store: KnowledgeStore, library_id: str, generation: str | None) -> None:
        self._store = store
        self.library_id = library_id
        self.part = library_name_part(library_id)
        self.generation = generation
        self.moved = False
        self.acting = False

    def still(self) -> bool:
        """Whether the decision read as the hold began still stands: no
        writer wrote these copies, and the library was not made again, on
        this thread inside the hold (:func:`copies_written`; another thread
        waits for the lock), and the library of this id is still the one
        read then (re-read now). *moved* is read after the re-read: a writer
        reached while it ran is seen (recheck 3, K1/N1)."""
        if self.moved:
            return False
        made = self._store.library_generation(self.library_id)
        return not self.moved and made == self.generation

    @contextmanager
    def removing(self) -> Iterator[None]:
        """The last check and the removal, one step under the copies lock
        (recheck 3, K1/N1): raise :class:`CopiesMoved` unless :meth:`still`
        -- nothing is removed then -- and, from the line after that check
        until the removal ends, refuse every write of these copies and every
        library made again under the id on this thread
        (:func:`copies_written` raises :class:`CopiesBeingRemoved`). Another
        thread waits for the lock. So a writer either comes before the
        check, which sees it and calls the removal off, or is refused before
        it writes: never written, then removed."""
        if not self.still():
            raise CopiesMoved(f"the copies of knowledge library {self.library_id!r} changed while "
                              f"their removal was decided")
        self.acting = True
        try:
            yield
        finally:
            self.acting = False


#: How many times a removal whose decision moved (:class:`CopiesMoved`) is
#: decided again, under a new hold, before it is left to the next pass.
_DECIDE_AGAIN = 3


def decided_again(removal: Callable[[], Any]) -> Any:
    """Run *removal* -- one that decides under a hold of a library's copies
    and makes each removal one step with its last check
    (:meth:`CopiesHeld.removing`) -- and,
    when its decision moved, run it again: each time it reads which library
    exists and what it holds anew. The last :class:`CopiesMoved` is raised."""
    for _attempt in range(_DECIDE_AGAIN - 1):
        try:
            return removal()
        except CopiesMoved:
            logger.info("[KnowledgeStore] a removal's decision moved under it; deciding again")
    return removal()

#: Test hook: called with the name of each step of a page publication, a
#: library delete and its keyword-index purge (fault injection,
#: ``tests/test_knowledge_publication.py``, ``tests/test_knowledge_store.py``).
#: None in production.
_FAULT: Callable[[str], None] | None = None


def _fault(point: str) -> None:
    if _FAULT is not None:
        _FAULT(point)


def _fold(value: str) -> str:
    """Search normal form for a chunk or query.

    Lazily imported: ``kazma_core.documents.arabic`` lives under the documents
    package, whose ``__init__`` imports modules that import *this* one. A
    module-level import would close that cycle at first use.
    """
    from kazma_core.documents.arabic import fold_for_search

    return fold_for_search(value)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


_MADE_LOCK = threading.Lock()
_LAST_MADE = [datetime.min.replace(tzinfo=UTC)]


def _made_iso() -> str:
    """When a library is made: its ``created_at``, which is its generation
    (:meth:`KnowledgeStore.library_generation`), so never one this process
    gave before. The Windows clock moves in 15.6 ms steps: a library deleted
    and made again within one step had its predecessor's generation, and
    every generation fence took the new library for the old one."""
    with _MADE_LOCK:
        made = max(datetime.now(UTC), _LAST_MADE[0] + timedelta(microseconds=1))
        _LAST_MADE[0] = made
    return made.isoformat()


#: A library's chunk count, counted whenever a library is read. The
#: chunk_count column is a cache several writers keep, and one missed: on
#: 2026-09-26 the live Knowledge page listed a library at 365 chunks while it
#: held 366. The column is still written, for older readers.
_CHUNK_COUNT_SQL = (
    "(SELECT COUNT(*) FROM knowledge_chunks c WHERE c.library_id = knowledge_libraries.id"
    " AND c.active = 1 AND c.tombstoned = 0) AS chunk_count"
)

#: The most the Knowledge Library's own pages may hold (KB-E10). It is
#: measured on ``knowledge.db`` alone -- used pages, freed pages excluded --
#: and enforced where work is admitted: a crawl or a page is refused before
#: anything is fetched. Reads never depend on it.
_MAX_KNOWLEDGE_BYTES = 1024**3

#: Room a crawl must have left when it is admitted.
_ADMISSION_HEADROOM_BYTES = 16 * 1024**2

#: The most one space's libraries may hold, once Spaces is enforced (Spaces
#: S1-13): the text of their active chunks. One space at its share is
#: refused new work; the others go on. The install quota above stays the
#: guard of the database file. Per-space limits become settings with S2-08.
_SPACE_QUOTA_BYTES = 256 * 1024**2
#: Each library's text, counted by the database itself in the transaction
#: that changes its searchable chunks (``knowledge_libraries.text_bytes``):
#: every writer -- a page, a document, a removal, a delete, a migration --
#: keeps it, since none can write a chunk without the triggers. A space's
#: use is the sum over its libraries, exact at every commit and cheap to
#: read inside one; it used to be a scan of the space's chunks kept for a
#: minute, and a second document was admitted at a full limit by the
#: measure taken before the first was published.
_TEXT_BYTES_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS knowledge_text_bytes_insert AFTER INSERT ON knowledge_chunks
WHEN NEW.active = 1 AND NEW.tombstoned = 0
BEGIN
    UPDATE knowledge_libraries SET text_bytes = text_bytes + LENGTH(CAST(NEW.content AS BLOB))
     WHERE id = NEW.library_id;
END;
CREATE TRIGGER IF NOT EXISTS knowledge_text_bytes_delete AFTER DELETE ON knowledge_chunks
WHEN OLD.active = 1 AND OLD.tombstoned = 0
BEGIN
    UPDATE knowledge_libraries SET text_bytes = text_bytes - LENGTH(CAST(OLD.content AS BLOB))
     WHERE id = OLD.library_id;
END;
CREATE TRIGGER IF NOT EXISTS knowledge_text_bytes_update
AFTER UPDATE OF content, active, tombstoned, library_id ON knowledge_chunks
BEGIN
    UPDATE knowledge_libraries SET text_bytes = text_bytes
        - CASE WHEN OLD.active = 1 AND OLD.tombstoned = 0 THEN LENGTH(CAST(OLD.content AS BLOB)) ELSE 0 END
     WHERE id = OLD.library_id;
    UPDATE knowledge_libraries SET text_bytes = text_bytes
        + CASE WHEN NEW.active = 1 AND NEW.tombstoned = 0 THEN LENGTH(CAST(NEW.content AS BLOB)) ELSE 0 END
     WHERE id = NEW.library_id;
END;
"""
#: These triggers have a cost a writer must keep low: a statement that fires
#: one opens a statement savepoint, and FTS5 writes its pending keyword rows
#: to a new segment at every savepoint. A page whose chunk and keyword
#: inserts alternated wrote a segment per chunk, and the merges that
#: followed grew with the whole index. So a transaction runs every statement
#: on ``knowledge_chunks`` before any on the keyword index (``publish_page``,
#: ``publish_document_version``; ``tests/test_knowledge_publication.py``
#: holds a page write's cost flat).
#: ``knowledge_meta`` key: the libraries' ``text_bytes`` were counted from
#: their chunks once, when the column and its triggers came.
_TEXT_BYTES_COUNTED = "text_bytes_counted"

#: Empties chunk rows as an unindex does (``unindex_document``): out of
#: retrieval, the text gone, the ids, version and hashes kept as tombstones.
_TAKE_OUT_SQL = ("UPDATE knowledge_chunks SET active = 0, tombstoned = 1, content = '', metadata_json = '{}', "
                 "document_title = '', section_header = '', char_count = 0")

#: FTS errors that are the query's own syntax, not the index failing.
_FTS_SYNTAX_MARKERS = ("fts5: syntax error", "unterminated string", "unknown special query",
                       "malformed match expression")


def _is_fts_syntax_error(exc: sqlite3.OperationalError) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _FTS_SYNTAX_MARKERS)


class KnowledgeStore:
    """SQLite-backed store for Knowledge Libraries and their chunks.

    Use :func:`get_knowledge_store` to obtain the process-wide singleton
    instead of constructing this class directly.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self._default = db_path is None
        self._db_path = Path(db_path or _default_db())
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        #: The last FTS storage failure (a missing, locked or corrupt index),
        #: for health; None while the index answers (KB-E11).
        self.fts_problem: str | None = None
        self._quota_warned = False
        self._init_db()
        # A delete whose process was killed before its keyword-index purge
        # finished left the purge due (KB-Q01): the next open finishes it.
        try:
            self.finish_pending_purge()
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] the keyword-index purge a delete left due could not run at "
                           "open; the maintenance pass tries again", exc_info=True)
        # A delete whose process died left its library closed to new
        # documents: opened again once that process is provably gone.
        try:
            self.clear_closures_left_behind()
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] the closures to new documents a stopped delete left could not "
                           "be checked at open; the next document published into the library checks its own",
                           exc_info=True)

    @property
    def path(self) -> Path:
        """The database file this store reads and writes."""
        return self._db_path

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def _get_conn(self) -> sqlite3.Connection:
        """The store's connection, opened with EVERY pragma (KB-E13).

        ``PRAGMA foreign_keys`` was set only by ``_init_db``: a connection
        reopened after :meth:`close` had none, so a later library delete
        left its chunks behind and a re-created library of the same id
        inherited them. The quota is a write limit, never a read one
        (KB-E10): a file already past it still opens.
        """
        if self._conn is None:
            conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            if conn.execute("PRAGMA page_count").fetchone()[0] == 0:
                # A new file reclaims freed pages on request (``compact``),
                # without VACUUM -- which would renumber the rowids the
                # keyword index is keyed by.
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
            apply_sqlite_pragmas(conn)
            conn.execute("PRAGMA foreign_keys = ON")
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
            pages = max(1, _MAX_KNOWLEDGE_BYTES // page_size)
            actual = conn.execute(f"PRAGMA max_page_count={pages}").fetchone()[0]
            if actual > pages and not self._quota_warned:
                self._quota_warned = True
                logger.warning(
                    "[KnowledgeStore] %s is larger than its %d-byte quota; reading works, "
                    "new pages are refused until libraries are deleted and the store compacted",
                    self._db_path.name, _MAX_KNOWLEDGE_BYTES,
                )
            self._conn = conn
        return self._conn

    def _rollback_or_discard(self, conn: sqlite3.Connection) -> None:
        """End a transaction this store opened and did not commit, with the
        store lock held: ``ROLLBACK``. When that cannot be confirmed -- the
        rollback raised, or the connection still holds a transaction -- the
        connection is closed (which ends it) and the next call opens another.
        A transaction left open kept its snapshot for every later read on
        the shared connection, and a write one the write lock (the seventh
        re-check, Part 1: a refused snapshot ``COMMIT`` left an unindexed
        document searchable here). Never raises: the failure that got here is
        the one the caller says. Nothing to end (committed, or never begun):
        nothing is done."""
        try:
            if not conn.in_transaction:
                return
            conn.execute("ROLLBACK")
            if not conn.in_transaction:
                return
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] a transaction could not be rolled back; its connection is "
                           "closed and the next call opens another", exc_info=True)
        if self._conn is conn:
            self._conn = None
        try:
            conn.close()  # closing ends the transaction: SQLite rolls it back
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] a connection whose transaction could not be rolled back did "
                           "not close cleanly", exc_info=True)

    def _init_db(self) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.executescript(_SCHEMA)
            # Idempotent column migration: SQLite has no ADD COLUMN IF NOT
            # EXISTS, so probe PRAGMA table_info and ALTER only when the
            # column is missing. Mirrors the WorkspaceStore pattern.
            self._migrate_library_columns(conn)
            self._migrate_chunk_columns(conn)
            self._migrate_status_columns(conn)
            self._ensure_text_bytes(conn)
            if self._default:
                self._move_legacy_tables(conn)
            self._ensure_fts_layout(conn)

    # ------------------------------------------------------------------
    # Schema upkeep
    # ------------------------------------------------------------------

    @staticmethod
    def _meta(conn: sqlite3.Connection, key: str) -> str | None:
        row = conn.execute("SELECT value FROM knowledge_meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    @staticmethod
    def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO knowledge_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _ensure_fts_layout(self, conn: sqlite3.Connection) -> None:
        """Rebuild the keyword index once when its layout or fold changed.

        FTS5 virtual tables cannot be ALTERed, but the index is derived data
        -- ``knowledge_chunks`` is the source of truth -- so a rebuild is
        safe. It runs when the index is not keyed by rowid yet (KB-E06) or
        was folded by another version of the fold (KB-E11); both are
        recorded in ``knowledge_meta``.
        """
        if (self._meta(conn, "fts_layout") == _FTS_LAYOUT
                and self._meta(conn, "fold_version") == str(KB_FOLD_VERSION)):
            return
        self._rebuild_fts_locked(conn, reason="layout or fold version changed")

    def _rebuild_fts_locked(self, conn: sqlite3.Connection, *, reason: str) -> int | None:
        """Drop and repopulate the keyword index in ONE transaction.

        The connection runs in autocommit, so an unwrapped ``DROP TABLE``
        would commit on the spot: a failed repopulate would leave no index
        and every keyword search empty. ``BEGIN IMMEDIATE`` also takes the
        write lock first, so two processes opening the store serialize.
        Returns the number of chunks indexed, None when it could not run.
        """
        logger.info("[KnowledgeStore] Rebuilding the keyword index (%s)", reason)
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] keyword index rebuild deferred (database busy)")
            return None
        try:
            conn.execute("DROP TABLE IF EXISTS knowledge_chunks_fts")
            conn.execute(_FTS_SCHEMA.strip().rstrip(";"))
            rows = conn.execute(
                "SELECT rowid, content, library_id, source_url, id FROM knowledge_chunks "
                "WHERE active = 1 AND tombstoned = 0"
            ).fetchall()
            conn.executemany(
                "INSERT INTO knowledge_chunks_fts "
                "(rowid, content, folded, library_id, source_url, chunk_id) VALUES (?, ?, ?, ?, ?, ?)",
                [(r[0], r[1], _fold(r[1] or ""), r[2], r[3], r[4]) for r in rows],
            )
            self._set_meta(conn, "fts_layout", _FTS_LAYOUT)
            self._set_meta(conn, "fold_version", str(KB_FOLD_VERSION))
            # A new index holds no deleted row's words: no purge is owed.
            conn.execute("DELETE FROM knowledge_meta WHERE key = ?", (_PURGE_DUE_KEY,))
            conn.execute("COMMIT")
            logger.info("[KnowledgeStore] keyword index rebuilt (%d chunks)", len(rows))
            self.fts_problem = None
            return len(rows)
        except sqlite3.Error:
            self._rollback_or_discard(conn)
            logger.warning(
                "[KnowledgeStore] keyword index rebuild failed; the existing index is intact "
                "and the rebuild will be retried", exc_info=True,
            )
            return None

    def _move_legacy_tables(self, conn: sqlite3.Connection) -> None:
        """Move an older install's Knowledge tables out of ``settings.db``, once.

        Copied by explicit column names into this file's own schema (never
        a schema of the copy's), checked by count, and only then dropped
        from ``settings.db``. A copy that cannot finish leaves both files
        as they were and is tried at the next open.
        """
        from kazma_core.paths import settings_db

        legacy = Path(settings_db())
        if not legacy.exists() or legacy.resolve() == self._db_path.resolve():
            return
        try:
            from kazma_core.db.sqlite_session import connect_read_only
            probe = connect_read_only(legacy)
        except sqlite3.Error:
            return
        try:
            has = probe.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_libraries'"
            ).fetchone()
        except sqlite3.Error:
            has = None
        finally:
            probe.close()
        if not has:
            # The tables went with an earlier build's move, which left their
            # pages -- the libraries' text -- free in the file: compact once.
            if (self._meta(conn, "legacy_settings_moved") is not None
                    and self._meta(conn, "legacy_settings_compacted") is None
                    and _compact_settings_db(str(legacy))):
                self._set_meta(conn, "legacy_settings_compacted", _now_iso())
            return
        if self._meta(conn, "legacy_settings_moved") is None:
            if not copy_legacy_knowledge(conn, str(legacy)):
                return
            self._rebuild_fts_locked(conn, reason="moved from settings.db")
            self._set_meta(conn, "legacy_settings_moved", _now_iso())
        if _drop_legacy_tables(str(legacy)) and _compact_settings_db(str(legacy)):
            self._set_meta(conn, "legacy_settings_compacted", _now_iso())

    @staticmethod
    def _migrate_library_columns(conn: sqlite3.Connection) -> None:
        """Idempotent ALTER TABLE for knowledge_libraries columns."""
        from kazma_core.db.sqlite_columns import add_missing_columns

        add_missing_columns(
            conn,
            "knowledge_libraries",
            (
                ("archived", "INTEGER NOT NULL DEFAULT 0"),
                ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
                # The scope the owner chose for this library's crawls, which
                # its refreshes keep ('' = Kazma's default).
                ("crawl_scope", "TEXT NOT NULL DEFAULT ''"),
                ("crawl_page_limit", "INTEGER"),
                # The bytes of its searchable chunks (_TEXT_BYTES_TRIGGERS).
                ("text_bytes", "INTEGER NOT NULL DEFAULT 0"),
                # The part of a held-page check its refreshes have earned and
                # not yet taken (under one: ``take_revisit_turns``).
                ("revisit_credit", "REAL NOT NULL DEFAULT 0"),
            ),
        )
        add_missing_columns(conn, "knowledge_removals_due", (("crawl_jobs", "TEXT"),))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kl_tenant ON knowledge_libraries(tenant_id)")

    @staticmethod
    def _migrate_chunk_columns(conn: sqlite3.Connection) -> None:
        """Add citation/version columns without rebuilding existing KB data."""
        from kazma_core.db.sqlite_columns import add_missing_columns

        add_missing_columns(
            conn,
            "knowledge_chunks",
            (
                ("metadata_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("document_id", "TEXT"),
                ("version_id", "TEXT"),
                ("source_sha256", "TEXT"),
                ("active", "INTEGER NOT NULL DEFAULT 1"),
                ("tombstoned", "INTEGER NOT NULL DEFAULT 0"),
                # When a crawl last asked the site for this web page (a
                # refresh asks the least recently asked first,
                # ``web_pages_due``); NULL: never since it was stored.
                ("checked_at", "TEXT"),
                # The document publication that wrote the row: a token of
                # its own per publication (``publish_document_version``),
                # so a publication's undo touches only what it wrote -- a
                # newer publication of the same version has the same chunk
                # ids and other rowids may be reused ('' for web pages).
                ("publication", "TEXT NOT NULL DEFAULT ''"),
                # The document's order (the same number the Documents store
                # keeps, ``documents.repository.SEQUENCE_COLUMN``): the
                # publication that wrote the row, or the unindex that took it
                # out. A publication's random token names it; this says what
                # came first (the ninth re-check).
                ("index_sequence", "INTEGER NOT NULL DEFAULT 0"),
                # The latest unindex of the document from the library known
                # when the row was written or taken out: carried onto the
                # rows of every later publication, so a write of the same
                # version, which replaces the rows an unindex left, keeps
                # the evidence of that withdrawal (the ninth re-check).
                ("withdrawn_sequence", "INTEGER NOT NULL DEFAULT 0"),
            ),
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_kc_document
               ON knowledge_chunks(library_id, document_id, version_id, active)"""
        )

    def _ensure_text_bytes(self, conn: sqlite3.Connection) -> None:
        """Each library's text counted by the database (:data:`_TEXT_BYTES_TRIGGERS`);
        a store opened for the first time with them counts every library
        once, in the transaction that records it counted."""
        conn.executescript(_TEXT_BYTES_TRIGGERS)
        if self._meta(conn, _TEXT_BYTES_COUNTED) is not None:
            return
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE knowledge_libraries SET text_bytes = (SELECT COALESCE(SUM(LENGTH(CAST(c.content AS BLOB))), 0)"
                " FROM knowledge_chunks c WHERE c.library_id = knowledge_libraries.id"
                " AND c.active = 1 AND c.tombstoned = 0)")
            self._set_meta(conn, _TEXT_BYTES_COUNTED, _now_iso())
            conn.execute("COMMIT")
        finally:
            self._rollback_or_discard(conn)  # anything raised: nothing is counted, and the next open counts

    @staticmethod
    def _migrate_status_columns(conn: sqlite3.Connection) -> None:
        """The vector store a coverage record was measured on (KB-Q01): a
        record without one is shown as not checked until the next pass."""
        from kazma_core.db.sqlite_columns import add_missing_columns

        add_missing_columns(conn, "knowledge_vector_status", (("store_id", "TEXT NOT NULL DEFAULT ''"),))

    # ------------------------------------------------------------------
    # FTS rows, by rowid (KB-E06)
    # ------------------------------------------------------------------

    @staticmethod
    def _fts_insert(conn: sqlite3.Connection, rowid: int, content: str, library_id: str,
                    source_url: str, chunk_id: str) -> None:
        conn.execute(
            "INSERT INTO knowledge_chunks_fts (rowid, content, folded, library_id, source_url, chunk_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (rowid, content, _fold(content), library_id, source_url, chunk_id),
        )

    @staticmethod
    def _fts_delete(conn: sqlite3.Connection, rows: list[tuple[int, str]]) -> None:
        """Delete the index rows of ``(rowid, chunk_id)`` pairs: a rowid
        lookup each, checked against the chunk id so a row never deletes
        another chunk's entry."""
        if rows:
            conn.executemany(
                "DELETE FROM knowledge_chunks_fts WHERE rowid = ? AND chunk_id = ?",
                [(int(r), str(c)) for r, c in rows],
            )

    # ------------------------------------------------------------------
    # Library CRUD
    # ------------------------------------------------------------------

    @staticmethod
    def _current_tenant() -> str:
        """The space this work is in (``require_tenant_id``): the bound
        space, the owner's while Spaces is not enforced, and
        ``NoSpaceBound`` once it is and nothing is bound."""
        from kazma_core.tenant_isolation import require_tenant_id

        return require_tenant_id()

    @staticmethod
    def _tenant_filter_enabled() -> bool:
        """Whether reads keep to the caller's space: always once Spaces is
        enforced (S1-13; the opt-out below is the older multi-user mode's),
        else on an install with platform users or in production."""
        import os

        from kazma_core.spaces.scope import spaces_enforced

        if spaces_enforced():
            return True
        if (os.environ.get("KAZMA_TENANT_FILTER") or "1").strip().lower() in (
            "0", "false", "off", "no",
        ):
            return False
        # multi_user_or_production never raises, and fails closed (a broken
        # user store is multi-user); a False here used to undo that.
        from kazma_core.tenant_isolation import multi_user_or_production

        return multi_user_or_production()

    @staticmethod
    def _checked_text(value: str, what: str) -> str:
        text = (value or "").strip()
        if len(text) > MAX_LIBRARY_TEXT:
            raise ValueError(f"The library {what} is longer than {MAX_LIBRARY_TEXT} characters.")
        return text

    def library_id_for(self, raw: str) -> str:
        """The id a library made from *raw* gets in the caller's space
        (:func:`_library_id_in_space`). Not enforced: the slug, exactly as
        before Spaces."""
        from kazma_core.spaces.scope import spaces_enforced

        if not spaces_enforced():
            return _slugify_library_id(raw)
        return _library_id_in_space(raw, self._current_tenant())

    def own_library_id(self, raw: str) -> str:
        """The id *raw* names when it is looked up, in the caller's space.

        Every route and tool that takes a library id resolves it here first
        and uses the answer from then on: checking ``get_library(x)`` and
        then reading ``x``'s chunks read another space's library whenever
        ``x`` was its id. Not enforced: *raw* itself, as before Spaces."""
        from kazma_core.spaces.scope import spaces_enforced

        if not spaces_enforced():
            return str(raw or "")
        return _library_id_in_space(raw, self._current_tenant())

    def create_library(
        self,
        library_id: str,
        name: str,
        *,
        description: str = "",
        seed_url: str = "",
    ) -> dict[str, Any]:
        """Create a new library row. Raises ``sqlite3.IntegrityError`` if the
        id already exists — callers should use :meth:`get_library` first or
        switch to upsert semantics. A seed that is not an http(s) URL raises
        :class:`KnowledgeUrlRefused` (KB-S09); a library past
        :func:`library_ceiling`, counted in the same write transaction,
        raises :class:`KnowledgeLibraryLimit` (KB-Q01), and one past its
        space's own limit, counted there too, :class:`KnowledgeSpaceLibraryLimit`
        (once Spaces is enforced; the soak S4-09)."""
        now = _made_iso()
        # Library IDs become ChromaDB collection names + URL path segments,
        # so they must be slugs (lowercase [a-z0-9_-]), marked with their
        # space for a space other than the owner's (Spaces S1-13).
        lib_id = self.library_id_for(library_id)
        if not lib_id:
            raise ValueError("library_id must not be empty")
        seed = validate_web_url(seed_url, allow_empty=True)
        display = self._checked_text(name, "name") or lib_id
        about = self._checked_text(description, "description")
        tenant_id = self._current_tenant()
        ceiling = library_ceiling()
        space_limit = self._space_library_limit(tenant_id)
        # Before the row: a removal this thread holds open decided for
        # another library (moved), or is removing now (refused, nothing
        # made; recheck 3, K1/N1).
        copies_written(lib_id)
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                held = conn.execute("SELECT COUNT(*) FROM knowledge_libraries").fetchone()[0]
                if held >= ceiling:
                    raise KnowledgeLibraryLimit(ceiling)
                if space_limit is not None and self._space_holds(conn, tenant_id) >= space_limit:
                    raise KnowledgeSpaceLibraryLimit(space_limit)
                conn.execute(
                    """INSERT INTO knowledge_libraries
                       (id, name, description, seed_url, auto_inject,
                        chunk_count, created_at, updated_at, tenant_id)
                       VALUES (?, ?, ?, ?, 0, 0, ?, ?, ?)""",
                    (lib_id, display, about, seed, now, now, tenant_id),
                )
                conn.execute("COMMIT")
            except Exception:
                self._rollback_or_discard(conn)
                raise
        logger.info("[KnowledgeStore] Created library %r tenant=%s", lib_id, tenant_id)
        return self.get_library(lib_id)  # type: ignore[return-value]

    def list_libraries(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        """List libraries. Active only by default; pass ``include_archived=True``
        for the archive tab. Archived libraries are excluded from the main
        list, from auto-inject and from searches across libraries; an
        explicit search by the library's id still reads them.

        Multi-user/production scopes to the current tenant_id.
        """
        tenant_clause = ""
        params: list[Any] = []
        if self._tenant_filter_enabled():
            tenant_clause = " AND tenant_id = ?"
            params.append(self._current_tenant())
        with self._lock:
            conn = self._get_conn()
            if include_archived:
                rows = conn.execute(
                    f"""SELECT id, name, description, seed_url, auto_inject, archived,
                              {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                       FROM knowledge_libraries
                       WHERE 1=1{tenant_clause}
                       ORDER BY created_at""",
                    params,
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""SELECT id, name, description, seed_url, auto_inject, archived,
                              {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                       FROM knowledge_libraries WHERE archived = 0{tenant_clause}
                       ORDER BY created_at""",
                    params,
                ).fetchall()
        return [self._library_row_to_dict(r) for r in rows]

    def list_archived_libraries(self) -> list[dict[str, Any]]:
        """Return only archived libraries (for the Archived tab)."""
        tenant_clause = ""
        params: list[Any] = []
        if self._tenant_filter_enabled():
            tenant_clause = " AND tenant_id = ?"
            params.append(self._current_tenant())
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"""SELECT id, name, description, seed_url, auto_inject, archived,
                          {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                   FROM knowledge_libraries WHERE archived = 1{tenant_clause}
                   ORDER BY updated_at DESC""",
                params,
            ).fetchall()
        return [self._library_row_to_dict(r) for r in rows]

    def archive_library(self, library_id: str, archived: bool = True) -> bool:
        """Set the archived flag on a library. Returns True if updated.

        Archiving hides a library from the main list, from auto-inject and
        from searches across libraries WITHOUT deleting its chunks: an
        explicit search by its id still reads them. Use :meth:`delete_library`
        for permanent removal. A library the caller may not read is not
        found (it was archived whatever its space).
        """
        found = self.get_library(library_id)
        if found is None:
            return False
        library_id = found["id"]
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                cur = conn.execute(
                    "UPDATE knowledge_libraries SET archived = ?, updated_at = ? WHERE id = ?",
                    (1 if archived else 0, _now_iso(), library_id),
                )
                conn.execute("COMMIT")
                return cur.rowcount > 0
            except Exception:
                self._rollback_or_discard(conn)
                raise

    def library_exists(self, library_id: str) -> bool:
        """Whether a library of this id exists, whatever its tenant (a crawl
        asks it before each page: a deleted library stops its crawl)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT 1 FROM knowledge_libraries WHERE id = ?", (library_id,)
            ).fetchone()
        return row is not None

    @contextmanager
    def hold_crawl_generation(self, library_id: str) -> Iterator[str | None]:
        """Serialize a crawl claim with archive, deletion and recreation.

        Only a local journal claim runs inside this SQLite write reservation.
        No resolver, fetch, or callback into the library runs under the hold.
        """
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                generation = self._active_generation(conn, library_id)
                if generation:
                    self._refuse_if_closed(conn, library_id, generation)
                yield generation
            finally:
                self._rollback_or_discard(conn)

    @staticmethod
    def _active_generation(conn: sqlite3.Connection, library_id: str) -> str | None:
        row = conn.execute(
            "SELECT created_at FROM knowledge_libraries WHERE id = ? AND archived = 0", (library_id,)
        ).fetchone()
        return str(row[0]) if row else None

    def active_crawl_generation(self, library_id: str) -> str | None:
        with self._lock:
            return self._active_generation(self._get_conn(), library_id)

    def library_generation(self, library_id: str) -> str | None:
        """Which library of this id exists now, whatever its tenant: when it
        was made (its ``created_at``), or None when there is none. A library
        deleted and made again under the same id is another generation, so a
        page admitted for the old one is never published, embedded or kept
        for the new one (:meth:`publish_page`, ``knowledge_ingest``)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT created_at FROM knowledge_libraries WHERE id = ?", (library_id,)
            ).fetchone()
        return str(row[0]) if row is not None else None

    @contextmanager
    def copies(self, library_id: str) -> Iterator[CopiesHeld]:
        """Hold *library_id*'s copies lock (:func:`copies_lock`) and yield
        the hold (:class:`CopiesHeld`): which library of this id exists now
        (``generation``, :meth:`library_generation`; None: none). The one
        rule for the copies outside knowledge.db, read at the moment each
        acts: a writer writes only into the generation it was admitted for
        (:meth:`writing_copies`); a remover removes a vector or a fetched
        page only when the library existing now does not hold it, and a
        whole collection or folder only when none exists -- and checks, as
        one step with each removal, that what it decided by still stands
        (:meth:`CopiesHeld.removing`): the lock is reentrant, and a writer
        this thread reached inside the hold, or a library made again here,
        moved it, or is refused while the removal runs."""
        with copies_lock(library_id):
            held = CopiesHeld(self, library_id, self.library_generation(library_id))
            holds = _open_holds()
            holds.append(held)
            try:
                yield held
            finally:
                holds.remove(held)

    @contextmanager
    def writing_copies(self, library_id: str, generation: str) -> Iterator[None]:
        """Hold *library_id*'s copies lock while it is still the library
        made at *generation*; raises :class:`KnowledgeLibraryGone` when it
        was deleted (or deleted and made again) since -- nothing is
        written then. Every hold of these copies this thread has open is
        moved (:func:`copies_written`): a removal decided there never
        removes what is written here, and one removing right now refuses
        the write (:class:`CopiesBeingRemoved`)."""
        with self.copies(library_id) as held:
            if held.generation is None or held.generation != generation:
                raise KnowledgeLibraryGone(
                    f"knowledge library {library_id!r} was deleted while the page was stored")
            copies_written(library_id)
            yield

    def holds_page(self, library_id: str, source_url: str) -> bool:
        """Whether the library holds *source_url* as a searchable web page."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT 1 FROM knowledge_chunks WHERE library_id = ? AND source_url = ?
                     AND document_id IS NULL AND active = 1 AND tombstoned = 0 LIMIT 1""",
                (library_id, source_url),
            ).fetchone()
        return row is not None

    def held_chunk_ids(self, library_id: str, chunk_ids: list[str], *,
                       generation: str | None = None, publication: str | None = None) -> set[str]:
        """Which of *chunk_ids* the library holds as searchable chunks. With
        *generation*: none unless the library of this id is still the one
        made then (:meth:`library_generation`), read in one snapshot with
        the chunks -- a publication's record asks it of the library it
        published into (``documents.knowledge``). With *publication*: only
        the chunks that publication wrote -- a record names the publication
        current in the snapshot it is written by, never one replaced since
        (the ninth re-check: a replay held back past an unindex and a newer
        publication recorded the older token).

        The snapshot is a read transaction opened here and ended with a
        rollback, never a commit: a ``COMMIT`` that failed left it open, and
        every later read on the shared connection reused it -- a document
        unindexed by another connection stayed searchable here (the seventh
        re-check, Part 1). A rollback that cannot be confirmed discards the
        connection (:meth:`_rollback_or_discard`). A transaction a caller
        has open is read inside and left as it is."""
        held: set[str] = set()
        with self._lock:
            conn = self._get_conn()
            snapshot = not conn.in_transaction
            if snapshot:
                conn.execute("BEGIN")  # one read: the library and every chunk
            try:
                try:
                    self._still_generation(conn, library_id, generation)
                except KnowledgeLibraryGone:
                    return held  # deleted, or deleted and made again: holds none of them
                of = "" if publication is None else " AND publication = ?"
                for start in range(0, len(chunk_ids), 500):
                    part = chunk_ids[start:start + 500]
                    rows = conn.execute(
                        f"""SELECT id FROM knowledge_chunks WHERE library_id = ? AND active = 1
                              AND tombstoned = 0{of} AND id IN ({",".join("?" * len(part))})""",
                        (library_id, *(() if publication is None else (publication,)), *part),
                    ).fetchall()
                    held.update(str(r[0]) for r in rows)
            finally:
                if snapshot:  # read only: ended without a commit that could fail and stay open
                    self._rollback_or_discard(conn)
        return held

    # ── copies a delete still owes the removal of (REMOVAL_COPIES) ──────

    def owe_removal(self, library_id: str, copy: str, generation: str, *,
                    crawl_jobs: dict[str, float] | None = None) -> None:
        """Record, before anything is removed, that *copy* of the library
        made at *generation* must go. Kept until :meth:`removal_done` names
        that generation. A removal already owed for the same generation
        keeps when it started and its attempts; one of another generation
        (the library made again and deleted again) replaces it -- the copy
        is the same collection or folder -- and starts its own count."""
        if copy not in REMOVAL_COPIES:
            raise ValueError(f"unknown copy {copy!r}")
        # The snapshot contains job ids and creation times only. A delayed
        # delete cannot replace a newer generation's snapshot after id reuse.
        snapshot = json.dumps(crawl_jobs) if crawl_jobs is not None else None
        with self._lock:  # autocommit: the statement is its own transaction
            # Every SET expression reads the row as it was before the update.
            self._get_conn().execute(
                """INSERT INTO knowledge_removals_due (library_id, copy, generation, since, crawl_jobs)
                   SELECT ?, ?, ?, ?, ? WHERE ? IS NULL OR EXISTS (
                       SELECT 1 FROM knowledge_libraries WHERE id = ? AND created_at = ?)
                   ON CONFLICT(library_id, copy) DO UPDATE SET
                     since = CASE WHEN generation = excluded.generation THEN since ELSE excluded.since END,
                     attempts = CASE WHEN generation = excluded.generation THEN attempts ELSE 0 END,
                     error = CASE WHEN generation = excluded.generation THEN error ELSE '' END,
                     crawl_jobs = excluded.crawl_jobs, generation = excluded.generation""",
                (library_id, copy, str(generation), _now_iso(), snapshot, snapshot, library_id, generation),
            )

    def removal_done(self, library_id: str, copy: str, generation: str) -> None:
        """*copy* owed for the library made at *generation* is confirmed
        gone. Only that removal is cleared: a newer delete's, recorded
        meanwhile under the same id, stays owed."""
        with self._lock:
            self._get_conn().execute(
                "DELETE FROM knowledge_removals_due WHERE library_id = ? AND copy = ? AND generation = ?",
                (library_id, copy, str(generation)))

    def removal_failed(self, library_id: str, copy: str, generation: str, error: str) -> int:
        """Count a failed attempt to remove *copy* owed for *generation*;
        returns the attempts so far (0 when that removal is no longer the
        one owed)."""
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                "UPDATE knowledge_removals_due SET attempts = attempts + 1, error = ? "
                "WHERE library_id = ? AND copy = ? AND generation = ?",
                (str(error)[:300], library_id, copy, str(generation)))
            row = conn.execute(
                "SELECT attempts FROM knowledge_removals_due WHERE library_id = ? AND copy = ? "
                "AND generation = ?", (library_id, copy, str(generation))).fetchone()
        return int(row[0]) if row is not None else 0

    def removals_owed(self, library_id: str | None = None) -> list[dict[str, Any]]:
        """The removals still owed (of one library, or of all), oldest first:
        ``library_id``, ``copy``, ``generation``, ``since``, ``attempts`` and
        the last ``error``."""
        sql = ("SELECT library_id, copy, generation, since, attempts, error, crawl_jobs FROM knowledge_removals_due"
               + (" WHERE library_id = ?" if library_id is not None else "") + " ORDER BY since, library_id, copy")
        with self._lock:
            rows = self._get_conn().execute(sql, (library_id,) if library_id is not None else ()).fetchall()
        return [{"library_id": str(r[0]), "copy": str(r[1]), "generation": str(r[2]), "since": str(r[3]),
                 "attempts": int(r[4]), "error": str(r[5] or ""),
                 **({"crawl_jobs": json.loads(r[6])} if r[6] is not None else {})} for r in rows]

    def get_library(self, library_id: str) -> dict[str, Any] | None:
        """The library *library_id* names, or None when there is none the
        caller may read. Once Spaces is enforced the id is read in the
        caller's space (:meth:`library_id_for`): another space's never."""
        library_id = self.own_library_id(library_id)
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                f"""SELECT id, name, description, seed_url, auto_inject, archived,
                          {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                   FROM knowledge_libraries WHERE id = ?""",
                (library_id,),
            ).fetchone()
        if row is None:
            return None
        lib = self._library_row_to_dict(row)
        # Cross-tenant read deny when multi-user/prod tenant filter is on
        if self._tenant_filter_enabled():
            from kazma_core.spaces.scope import space_of_record

            lib_tenant = space_of_record(lib.get("tenant_id"))  # none: before Spaces, the owner's
            if lib_tenant != self._current_tenant():
                return None
        return lib

    def crawl_scope(self, library_id: str) -> str:
        """The crawl scope the owner chose for *library_id* ('' = the default)."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT crawl_scope FROM knowledge_libraries WHERE id = ?", (library_id,)
            ).fetchone()
        return str(row[0] or "") if row is not None else ""

    def set_crawl_scope(self, library_id: str, scope: str) -> None:
        """Remember the crawl scope chosen for *library_id*; refreshes keep it."""
        with self._lock:  # autocommit: the statement is its own transaction
            self._get_conn().execute(
                "UPDATE knowledge_libraries SET crawl_scope = ? WHERE id = ?", (scope, library_id))

    def crawl_page_limit(self, library_id: str) -> int | None:
        """NULL inherits the install limit. Zero records an admin's explicit No limit."""
        lib = self.get_library(library_id)
        if lib is None:
            return None
        library_id = lib["id"]
        with self._lock:
            row = self._get_conn().execute(
                "SELECT crawl_page_limit FROM knowledge_libraries WHERE id = ?", (library_id,)
            ).fetchone()
            return row[0] if row is not None else None

    def set_crawl_page_limit(self, library_id: str, limit: int) -> None:
        """Keep the admitted choice for a later refresh of this library."""
        lib = self.get_library(library_id)
        if lib is None:
            raise KeyError(library_id)
        library_id = lib["id"]
        with self._lock:
            self._get_conn().execute(
                "UPDATE knowledge_libraries SET crawl_page_limit = ? WHERE id = ?", (limit, library_id))

    def take_revisit_turns(self, library_id: str, earned: float, *, most: int) -> int:
        """How many held pages this refresh of *library_id* asks the site for
        again: what it *earned* (a share of its page cap, which may be a
        fraction) added to what earlier refreshes earned and did not take,
        whole turns only, at most *most*. The fraction left is kept for the
        next refresh, so a cap too small for one turn a refresh still gives
        one every few refreshes. 0 for a library that is gone."""
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT revisit_credit FROM knowledge_libraries WHERE id = ?",
                                   (library_id,)).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return 0
                total = max(0.0, float(row[0] or 0.0)) + max(0.0, float(earned))
                whole = int(total)
                conn.execute("UPDATE knowledge_libraries SET revisit_credit = ? WHERE id = ?",
                             (total - whole, library_id))
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)
        return max(0, min(whole, int(most)))

    def get_library_for_tenant(
        self, library_id: str, tenant_id: str
    ) -> dict[str, Any] | None:
        """Resolve a library with an explicit, non-fallback tenant boundary."""
        tenant = str(tenant_id).strip()
        if not tenant:
            raise ValueError("tenant_id must not be empty")
        with self._lock:
            row = self._get_conn().execute(
                f"""SELECT id, name, description, seed_url, auto_inject, archived,
                          {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                   FROM knowledge_libraries WHERE id = ? AND tenant_id = ?""",
                (library_id, tenant),
            ).fetchone()
        return self._library_row_to_dict(row) if row is not None else None

    def update_library(
        self,
        library_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        seed_url: str | None = None,
        auto_inject: bool | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_library(library_id)
        if existing is None:
            return None
        library_id = existing["id"]  # the id in the caller's space (S1-13)
        new_name = self._checked_text(name, "name") if name is not None else existing["name"]
        new_desc = (self._checked_text(description, "description")
                    if description is not None else existing["description"])
        new_seed = (validate_web_url(seed_url, allow_empty=True)
                    if seed_url is not None else existing["seed_url"])
        new_auto = 1 if auto_inject else 0 if auto_inject is not None else existing["auto_inject"]
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                conn.execute(
                    """UPDATE knowledge_libraries
                       SET name = ?, description = ?, seed_url = ?,
                           auto_inject = ?, updated_at = ?
                       WHERE id = ?""",
                    (new_name or existing["name"], new_desc, new_seed, int(new_auto),
                     _now_iso(), library_id),
                )
                conn.execute("COMMIT")
            except Exception:
                self._rollback_or_discard(conn)
                raise
        return self.get_library(library_id)

    def delete_library(self, library_id: str, generation: str | None = None) -> bool:
        """Delete a library and all its chunks, in bounded batches (KB-E06).

        Each batch deletes up to :data:`_DELETE_BATCH` chunks and their
        keyword-index rows in its own transaction, and the store lock is
        released between batches, so searches and other writers never wait
        for a whole library. The library row goes last, then the deleted
        words leave the keyword index's segments (:meth:`purge_search_index`).
        Each batch records the purge as due in its own transaction, so a
        process killed before the purge ends leaves it to the next open or
        maintenance pass (:meth:`finish_pending_purge`), and a delete that
        finds the chunks already gone still purges.

        *generation* (:meth:`library_generation`), when given, is the library
        the delete was asked for: every batch and the last transaction
        check, inside it, that this is still the library of the id, and stop
        when it is not. A delete delayed past another one, the library made
        again meanwhile, removed the new library's row and every chunk by
        its id (recheck 2, X1).
        Returns ``True`` if the library existed and was removed.
        """
        deleted = False
        while True:
            with self._lock:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        self._still_generation(conn, library_id, generation)
                    except KnowledgeLibraryGone:
                        self._rollback_or_discard(conn)
                        logger.info("[KnowledgeStore] the library was deleted (or made again) by another "
                                    "delete; this one stops")
                        break
                    rows = conn.execute(
                        "SELECT rowid, id FROM knowledge_chunks WHERE library_id = ? LIMIT ?",
                        (library_id, _DELETE_BATCH),
                    ).fetchall()
                    if not rows:
                        cur = conn.execute("DELETE FROM knowledge_libraries WHERE id = ?", (library_id,))
                        conn.execute("DELETE FROM knowledge_vector_status WHERE library_id = ?", (library_id,))
                        # The closures to new documents go with the rows they
                        # kept documents out of (closed_to_documents): a
                        # process killed after this commit leaves none.
                        conn.execute("DELETE FROM knowledge_library_closures WHERE library_id = ?", (library_id,))
                        conn.execute("COMMIT")
                        deleted = cur.rowcount > 0
                        break
                    self._fts_delete(conn, [(r[0], r[1]) for r in rows])
                    conn.executemany("DELETE FROM knowledge_chunks WHERE rowid = ?", [(r[0],) for r in rows])
                    self._mark_purge_due(conn)
                    conn.execute("COMMIT")
                except Exception:
                    self._rollback_or_discard(conn)
                    raise
            _fault("delete_batch")
        _fault("library_row_deleted")
        if self._purge_due() is not None:
            try:
                self.purge_search_index()
            except sqlite3.Error:
                # The words are unsearchable already, and the purge stays
                # due: the next open or maintenance pass finishes it.
                logger.warning("[KnowledgeStore] the keyword index still holds the deleted library %r's "
                               "words (they are unsearchable); the next open or maintenance pass "
                               "purges them", library_id, exc_info=True)
        if deleted:
            logger.info("[KnowledgeStore] Deleted library %r and its chunks", library_id)
        return deleted

    @staticmethod
    def _mark_purge_due(conn: sqlite3.Connection) -> None:
        """Record, in the caller's transaction, that deleted rows' words are
        still in the keyword index's segments (:data:`_PURGE_DUE_KEY`)."""
        conn.execute(
            "INSERT INTO knowledge_meta (key, value) VALUES (?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1",
            (_PURGE_DUE_KEY,),
        )

    def _purge_due(self) -> str | None:
        """The purge mark's value, or None when no purge is owed."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT value FROM knowledge_meta WHERE key = ?", (_PURGE_DUE_KEY,)
            ).fetchone()
        return str(row[0]) if row is not None else None

    def finish_pending_purge(self) -> dict[str, Any] | None:
        """Finish a keyword-index purge a delete left due (KB-Q01): a process
        killed between a delete's commit and the end of its purge. Run at
        every open and by the maintenance pass; None when none is due."""
        if self._purge_due() is None:
            return None
        logger.info("[KnowledgeStore] finishing the keyword-index purge a delete left due")
        return self.purge_search_index()

    def purge_search_index(self) -> dict[str, Any]:
        """Rewrite the keyword index without the words of deleted rows (KB-Q01).

        FTS5 records a deleted row as a delete marker in a new segment; the
        row's words stay in the older segments of ``knowledge_chunks_fts_data``
        until a merge happens to reach them -- unsearchable, but on disk: the
        soak harness found every planted word of a deleted 10,000-chunk
        library there after the delete. This merges every segment into one
        (which drops deleted rows and their markers), in steps of
        :data:`_PURGE_STEP_PAGES` pages, each its own transaction with the
        store lock released between them, so a search or a writer never waits
        for the whole rewrite.

        A merge drops the markers only when the segment it writes is the
        oldest in the index, and when every segment sits on one level below
        the top FTS5 merges them one level up and keeps every marker, word
        included (the multi-day soak, 2026-10-15: 8 words of a library
        deleted at cycle 76). So the last transaction checks the shape the
        merge left and rebuilds the index when it is not one segment on the
        last level (:func:`kazma_core.db.fts5_purge.drop_deleted_rows`), and
        clears the purge mark -- unless a delete marked it again meanwhile.
        Returns the steps, the seconds and whether the index was rebuilt.
        """
        started = time.monotonic()
        due = self._purge_due()
        steps = 0
        pages = -_PURGE_STEP_PAGES  # negative: every segment may merge (a full merge starts)
        while True:
            with self._lock:
                conn = self._get_conn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    before = conn.total_changes
                    conn.execute("INSERT INTO knowledge_chunks_fts (knowledge_chunks_fts, rank) "
                                 "VALUES ('merge', ?)", (pages,))
                    # FTS5: a delta under 2 means the merge found nothing to do.
                    worked = conn.total_changes - before >= 2
                    conn.execute("COMMIT")
                except sqlite3.Error:
                    self._rollback_or_discard(conn)
                    raise
            steps += 1
            _fault("purge_step")
            if not worked:
                break
            pages = _PURGE_STEP_PAGES  # positive: continue the merge that started
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                outcome = drop_deleted_rows(conn, _FTS_TABLE)
                _fault("purge_checked")
                if due is not None:
                    conn.execute("DELETE FROM knowledge_meta WHERE key = ? AND value = ?", (_PURGE_DUE_KEY, due))
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)  # anything raised: the rebuild and the mark stay as they were
        seconds = time.monotonic() - started
        rebuilt = outcome == "rebuilt"
        logger.info("[KnowledgeStore] keyword index merged in %d step(s)%s, %.2f s", steps,
                    " and rebuilt" if rebuilt else "", seconds)
        return {"steps": steps, "seconds": round(seconds, 3), "rebuilt": rebuilt}

    def set_chunk_count(self, library_id: str, count: int) -> None:
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                conn.execute(
                    "UPDATE knowledge_libraries SET chunk_count = ?, updated_at = ? WHERE id = ?",
                    (int(count), _now_iso(), library_id),
                )
                conn.execute("COMMIT")
            except Exception:
                self._rollback_or_discard(conn)
                raise

    def list_auto_inject_libraries(self) -> list[dict[str, Any]]:
        """Return libraries with ``auto_inject = 1``, non-archived, tenant-scoped.

        Multi-user/production must not inject another tenant's corpus into
        the system prompt. Archived libraries stay searchable via explicit
        ``knowledge_search`` but must not auto-inject.
        """
        tenant_clause = ""
        params: list[Any] = []
        if self._tenant_filter_enabled():
            tenant_clause = " AND tenant_id = ?"
            params.append(self._current_tenant())
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"""SELECT id, name, description, seed_url, auto_inject, archived,
                          {_CHUNK_COUNT_SQL}, created_at, updated_at, tenant_id
                   FROM knowledge_libraries
                   WHERE auto_inject = 1 AND archived = 0{tenant_clause}
                   ORDER BY created_at""",
                params,
            ).fetchall()
        return [self._library_row_to_dict(r) for r in rows]

    def list_chunk_ids_for_source(self, library_id: str, source_url: str) -> list[str]:
        """Chunk IDs for one URL (used before re-ingest purge)."""
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT id FROM knowledge_chunks
                   WHERE library_id = ? AND source_url = ?
                     AND active = 1 AND tombstoned = 0""",
                (library_id, source_url),
            ).fetchall()
        return [r["id"] if isinstance(r, sqlite3.Row) else r[0] for r in rows]

    def active_chunk_sizes(self, library_id: str) -> dict[str, int]:
        """The library's searchable chunks (active, not tombstoned): id -> characters."""
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT id, char_count FROM knowledge_chunks
                   WHERE library_id = ? AND active = 1 AND tombstoned = 0""",
                (library_id,),
            ).fetchall()
        return {str(r[0]): int(r[1] or 0) for r in rows}

    def active_chunk_ids(self, library_id: str) -> set[str]:
        """Ids of the library's searchable chunks (active, not tombstoned)."""
        return set(self.active_chunk_sizes(library_id))

    def list_source_urls(self, library_id: str) -> list[str]:
        """Distinct source URLs indexed for a library."""
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT DISTINCT source_url FROM knowledge_chunks
                   WHERE library_id = ? AND source_url != ''
                     AND active = 1 AND tombstoned = 0
                   ORDER BY source_url""",
                (library_id,),
            ).fetchall()
        return [
            (r["source_url"] if isinstance(r, sqlite3.Row) else r[0]) or ""
            for r in rows
            if (r["source_url"] if isinstance(r, sqlite3.Row) else r[0])
        ]

    def web_page_urls(self, library_id: str, *, limit: int | None = None) -> list[str]:
        """The web pages a library holds (not Documents), in the order a
        refresh revisits them (:meth:`web_pages_due`)."""
        urls = [page.url for page in self.web_pages_due(library_id)]
        return urls if limit is None else urls[:max(0, int(limit))]

    def web_pages_due(self, library_id: str, *, now: datetime | None = None) -> list[HeldPage]:
        """The web pages a library holds (not Documents), the one a crawl
        asked the site about least recently first -- never asked since it
        was stored counts from its storing, a 404 a crawl recorded from that
        answer -- so each refresh moves on to the pages it asked about least
        recently. Ordered by storing time alone, every refresh asked for the
        same oldest pages and a removed page past them was never asked
        about; with the pages waiting to confirm a 404 always first, one
        that kept failing took every turn. Each says whether it waits to be
        confirmed gone, and whether a crawl now can (``due``: its first 404
        is :data:`_GONE_CONFIRM_S` old)."""
        cutoff = ((now or datetime.now(UTC)) - timedelta(seconds=_GONE_CONFIRM_S)).isoformat()
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT c.source_url,
                          MAX(MAX(COALESCE(c.checked_at, c.created_at)), COALESCE(g.last_seen, '')) AS asked_at,
                          g.gone_since
                   FROM knowledge_chunks c
                   LEFT JOIN knowledge_pages_gone g
                     ON g.library_id = c.library_id AND g.source_url = c.source_url
                   WHERE c.library_id = ? AND c.document_id IS NULL AND c.source_url != ''
                     AND c.active = 1 AND c.tombstoned = 0
                   GROUP BY c.source_url
                   ORDER BY asked_at, c.source_url""",
                (library_id,),
            ).fetchall()
        return [HeldPage(str(r[0]), str(r[1]), r[2] is not None, r[2] is not None and str(r[2]) <= cutoff)
                for r in rows if _is_web_url(str(r[0]))]

    def mark_checked(self, library_id: str, source_url: str, *, now: datetime | None = None) -> None:
        """Record that a crawl asked the site for this web page just now
        (:meth:`web_pages_due`). Nothing when the library does not hold it."""
        stamp = (now or datetime.now(UTC)).isoformat()
        with self._lock:  # autocommit: the statement is its own transaction
            self._get_conn().execute(
                """UPDATE knowledge_chunks SET checked_at = ?
                   WHERE library_id = ? AND source_url = ? AND document_id IS NULL""",
                (stamp, library_id, source_url),
            )

    def gone_record(self, library_id: str, source_url: str) -> dict[str, Any] | None:
        """What a crawl recorded of a page it found missing, or None."""
        with self._lock:
            row = self._get_conn().execute(
                """SELECT gone_since, last_seen, last_http, sightings FROM knowledge_pages_gone
                   WHERE library_id = ? AND source_url = ?""",
                (library_id, source_url),
            ).fetchone()
        return None if row is None else {"gone_since": row[0], "last_seen": row[1],
                                         "last_http": int(row[2]), "sightings": int(row[3])}

    @staticmethod
    def _still_generation(conn: sqlite3.Connection, library_id: str, generation: str | None) -> None:
        """Inside the caller's transaction: raise :class:`KnowledgeLibraryGone`
        when *generation* is given and the library of this id is no longer
        the one made then (deleted, or deleted and made again). A late
        cleanup -- a page an add or a crawl takes out -- never touches the
        library made again under the same id."""
        if generation is None:
            return
        row = conn.execute("SELECT created_at FROM knowledge_libraries WHERE id = ?", (library_id,)).fetchone()
        if row is None or str(row[0]) != generation:
            raise KnowledgeLibraryGone(f"knowledge library {library_id!r} was deleted since the work began")

    def page_gone(self, library_id: str, source_url: str, http_status: int | None, *,
                  now: datetime | None = None, generation: str | None = None) -> dict[str, Any]:
        """A crawl found a page missing (HTTP 404 or 410): record it, or take
        it out of the library, in ONE transaction.

        Returns ``{"outcome": "not_held" | "pending" | "removed",
        "retired_ids": [...]}``. Only a web page the library holds is
        touched (never a Document's chunks). ``removed`` when the site says
        the page is gone for good (410), or when a 404 was already recorded
        at least :data:`_GONE_CONFIRM_S` before; otherwise the 404 is
        recorded (``pending``) and the page stays searchable. The chunks
        leave the table and the keyword index like a replaced page's (their
        words stay in older index segments, unsearchable, until FTS5's own
        merges); the caller drops their vectors (``KnowledgeIndex``).
        *generation*, when given, is the library the crawl was for: one
        deleted since raises :class:`KnowledgeLibraryGone` and nothing is
        touched (:meth:`_still_generation`).
        """
        now = now or datetime.now(UTC)
        stamp = now.isoformat()
        status = int(http_status or 0)
        with self._lock:
            conn = self._get_conn()
            try:
                _fault("gone_begin")
                conn.execute("BEGIN IMMEDIATE")
                self._still_generation(conn, library_id, generation)
                held = conn.execute(
                    """SELECT rowid, id FROM knowledge_chunks
                       WHERE library_id = ? AND source_url = ? AND document_id IS NULL""",
                    (library_id, source_url),
                ).fetchall()
                record = conn.execute(
                    "SELECT gone_since FROM knowledge_pages_gone WHERE library_id = ? AND source_url = ?",
                    (library_id, source_url),
                ).fetchone()
                if not held:
                    if record is not None:
                        conn.execute("DELETE FROM knowledge_pages_gone WHERE library_id = ? AND source_url = ?",
                                     (library_id, source_url))
                    conn.execute("COMMIT")
                    return {"outcome": "not_held", "retired_ids": []}
                confirmed = record is not None and (
                    now - datetime.fromisoformat(str(record[0]))).total_seconds() >= _GONE_CONFIRM_S
                if status not in _GONE_AT_ONCE and not confirmed:
                    conn.execute(
                        """INSERT INTO knowledge_pages_gone
                           (library_id, source_url, gone_since, last_seen, last_http, sightings)
                           VALUES (?, ?, ?, ?, ?, 1)
                           ON CONFLICT(library_id, source_url) DO UPDATE SET
                             last_seen = excluded.last_seen, last_http = excluded.last_http,
                             sightings = sightings + 1""",
                        (library_id, source_url, stamp, stamp, status),
                    )
                    conn.execute("COMMIT")
                    return {"outcome": "pending", "retired_ids": []}
                self._take_out_locked(conn, library_id, source_url, held, stamp)
                conn.execute("COMMIT")
            finally:
                # Whatever ended the transaction early (a fault, a refusal,
                # a cancellation) leaves nothing half done.
                self._rollback_or_discard(conn)
        logger.info("[KnowledgeStore] took %d chunk(s) of %s out of library %s: the site no longer has it "
                    "(HTTP %s)", len(held), source_url[:120], library_id, status or "?")
        return {"outcome": "removed", "retired_ids": [str(r[1]) for r in held]}

    def _take_out_locked(self, conn: sqlite3.Connection, library_id: str, source_url: str,
                         held: list[Any], stamp: str) -> None:
        """Inside the caller's transaction: a web page's chunks leave the
        table and the keyword index, its missing-page record goes, and the
        library's count follows."""
        self._fts_delete(conn, [(r[0], r[1]) for r in held])
        _fault("gone_fts_deleted")
        conn.executemany("DELETE FROM knowledge_chunks WHERE rowid = ?", [(r[0],) for r in held])
        conn.execute("DELETE FROM knowledge_pages_gone WHERE library_id = ? AND source_url = ?",
                     (library_id, source_url))
        conn.execute(
            "UPDATE knowledge_libraries SET chunk_count = "
            "(SELECT COUNT(*) FROM knowledge_chunks WHERE library_id = ? AND active = 1 "
            "AND tombstoned = 0), updated_at = ? WHERE id = ?",
            (library_id, stamp, library_id),
        )
        _fault("gone_rows_deleted")

    def retire_page(self, library_id: str, source_url: str, *, keeper: str, now: datetime | None = None,
                    generation: str | None = None) -> dict[str, Any]:
        """A web page whose text the library now holds under another address
        (it redirects there, or the site gave it that page's text) leaves
        the library, in ONE transaction, as a removed page does
        (:meth:`page_gone`): its old text must not stay searchable beside
        the page that replaced it. Never a Document's chunks.

        Returns ``{"outcome": "retired" | "not_held" | "keeper_missing",
        "retired_ids": [...]}``; the caller drops the vectors
        (``KnowledgeIndex.retire_page``). *keeper* is the address that holds
        the text now: checked in the same transaction, and when the library
        does not hold it as a searchable page the old one stays
        (``keeper_missing``) -- the text is never left with no page. With
        *generation* (the library the page was stored into), one deleted
        since raises :class:`KnowledgeLibraryGone` and nothing is taken out:
        an add whose library was deleted and made again while it stored
        took the new library's own page at that address."""
        stamp = (now or datetime.now(UTC)).isoformat()
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._still_generation(conn, library_id, generation)
                kept = conn.execute(
                    """SELECT 1 FROM knowledge_chunks WHERE library_id = ? AND source_url = ?
                         AND document_id IS NULL AND active = 1 AND tombstoned = 0 LIMIT 1""",
                    (library_id, keeper),
                ).fetchone()
                if kept is None or keeper == source_url:
                    conn.execute("COMMIT")
                    return {"outcome": "keeper_missing", "retired_ids": []}
                held = conn.execute(
                    """SELECT rowid, id FROM knowledge_chunks
                       WHERE library_id = ? AND source_url = ? AND document_id IS NULL""",
                    (library_id, source_url),
                ).fetchall()
                if not held:
                    conn.execute("COMMIT")
                    return {"outcome": "not_held", "retired_ids": []}
                self._take_out_locked(conn, library_id, source_url, held, stamp)
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)
        logger.info("[KnowledgeStore] took %d chunk(s) of %s out of library %s: its text is held under "
                    "another address now", len(held), source_url[:120], library_id)
        return {"outcome": "retired", "retired_ids": [str(r[1]) for r in held]}

    def list_source_content_hashes(
        self, library_id: str, source_url: str
    ) -> list[str]:
        """Ordered content hashes for one URL (chunk_index order).

        Used by smart re-index: if the new page produces the same hash
        sequence, skip purge/embed entirely.
        """
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT content_hash FROM knowledge_chunks
                   WHERE library_id = ? AND source_url = ?
                     AND active = 1 AND tombstoned = 0
                   ORDER BY chunk_index ASC""",
                (library_id, source_url),
            ).fetchall()
        return [
            (r["content_hash"] if isinstance(r, sqlite3.Row) else r[0]) or ""
            for r in rows
        ]

    @contextmanager
    def closed_to_documents(self, library_id: str, generation: str) -> Iterator[None]:
        """Close the library made at *generation* to new documents for the
        block: a delete takes this before it reads the documents it tells
        the Documents platform about (:meth:`library_document_ids`), so each
        document publication either committed before and is in what it
        reads, or comes after and is refused (:class:`KnowledgeLibraryClosing`,
        nothing written; :meth:`publish_document_version`). A document
        published between the read and the rows' removal had its chunks
        removed with the library and its Documents record left behind --
        listed in a library that no longer exists, its own delete refused,
        put back by the restore reconcile into a library made again under
        the id.

        The closure is a row of the database (``knowledge_library_closures``:
        the library, its generation and the process holding it), written in
        a ``BEGIN IMMEDIATE`` transaction that checks the generation, so no
        publication of any process is between the check and the closure;
        raises :class:`KnowledgeLibraryGone` (nothing closed) when it is no
        longer that library. Every process's publication reads the row
        inside its own write transaction (the fifth re-check: a closure kept
        in the deleting process let another process's publication through).
        The row goes when the block ends, or with the library's rows in the
        delete's last transaction (:meth:`delete_library`); one left by a
        process that died, or by a removal that failed, is cleared once its
        holder is provably gone (:func:`_closure_left_behind`: at the next
        open, and by the next publication into the library)."""
        from kazma_core.documents.admission import current_owner

        token = uuid.uuid4().hex
        holder = current_owner()  # read before the write lock: it may mint the install id
        with _CLOSURES_LOCK:
            _CLOSURES_HELD.add(token)  # before the row: never found unheld while this delete runs
        closed = False
        try:
            with self._lock:
                conn = self._get_conn()
                conn.execute("BEGIN IMMEDIATE")  # after every publication in flight, before any to come
                try:
                    self._still_generation(conn, library_id, generation)
                    conn.execute(
                        """INSERT INTO knowledge_library_closures (token, library_id, generation, holder, since)
                           VALUES (?, ?, ?, ?, ?)""",
                        (token, library_id, str(generation), holder, _now_iso()))
                    conn.execute("COMMIT")
                    closed = True
                finally:
                    self._rollback_or_discard(conn)  # refused or failed: nothing closed
        finally:
            if not closed:
                with _CLOSURES_LOCK:
                    _CLOSURES_HELD.discard(token)
        try:
            yield
        finally:
            self._open_to_documents(token)

    def _open_to_documents(self, token: str) -> None:
        """End one closure: its row first, then the hold. A removal that
        fails leaves a row this process no longer holds, which the next
        publication into the library or the next open clears."""
        try:
            with self._lock:
                self._get_conn().execute("DELETE FROM knowledge_library_closures WHERE token = ?", (token,))
        except sqlite3.Error:
            logger.warning("[KnowledgeStore] a library delete's closure to new documents could not be removed; "
                           "the next document published into the library clears it", exc_info=True)
        finally:
            with _CLOSURES_LOCK:
                _CLOSURES_HELD.discard(token)

    def _refuse_if_closed(self, conn: sqlite3.Connection, library_id: str, generation: str) -> None:
        """Inside the caller's write transaction: raise
        :class:`KnowledgeLibraryClosing` while a delete of the library made
        at *generation* holds it closed to new documents
        (:meth:`closed_to_documents`). Closures whose delete is provably
        over (:func:`_closure_left_behind`) are removed in that transaction
        instead, so a delete whose process died does not keep the library
        closed until the next open."""
        rows = conn.execute(
            "SELECT token, holder FROM knowledge_library_closures WHERE library_id = ? AND generation = ?",
            (library_id, generation)).fetchall()
        if not rows:
            return
        left = [str(r[0]) for r in rows if _closure_left_behind(str(r[0]), str(r[1]))]
        if len(left) < len(rows):
            raise KnowledgeLibraryClosing(f"knowledge library {library_id!r} is being deleted")
        conn.executemany("DELETE FROM knowledge_library_closures WHERE token = ?", [(t,) for t in left])
        logger.warning("[KnowledgeStore] library %r was closed to new documents by %d delete(s) that ended "
                       "without opening it again; it is open again", library_id, len(left))

    def clear_closures_left_behind(self) -> int:
        """Remove every closure to new documents whose delete is provably
        over (:func:`_closure_left_behind`); run at every open. Returns how
        many were removed. A closure whose holder may still be running stays."""
        with self._lock:
            rows = self._get_conn().execute("SELECT token, holder FROM knowledge_library_closures").fetchall()
        left = [str(r[0]) for r in rows if _closure_left_behind(str(r[0]), str(r[1]))]
        if left:
            # A token is one closure and its holder never comes back, so the
            # removal needs no transaction with the check.
            with self._lock:
                self._get_conn().executemany(
                    "DELETE FROM knowledge_library_closures WHERE token = ?", [(t,) for t in left])
            logger.warning("[KnowledgeStore] %d closure(s) to new documents left by a library delete that "
                           "stopped were removed; those libraries take documents again", len(left))
        return len(left)

    def library_closures(self, library_id: str | None = None) -> list[dict[str, str]]:
        """The closures to new documents in the database (of one library, or
        of all), oldest first: ``library_id``, ``generation``, ``holder``
        and ``since``."""
        sql = ("SELECT library_id, generation, holder, since FROM knowledge_library_closures"
               + (" WHERE library_id = ?" if library_id is not None else "") + " ORDER BY since, token")
        with self._lock:
            rows = self._get_conn().execute(sql, (library_id,) if library_id is not None else ()).fetchall()
        return [{"library_id": str(r[0]), "generation": str(r[1]), "holder": str(r[2]), "since": str(r[3])}
                for r in rows]

    def library_document_ids(self, library_id: str, *, generation: str | None = None,
                             taken_out: bool = False) -> list[tuple[str, str]]:
        """``(tenant, document)`` for every document with searchable chunks in
        the library: what the Documents platform is told when the library
        is deleted (KB-E08). With *taken_out*, every document the library
        holds a row of, searchable or taken out (tombstones): a library
        that holds none never had a document recorded in it. *generation*,
        when given, is the library the delete read: read in one transaction
        with the documents, a library made again since raises
        :class:`KnowledgeLibraryGone` (recheck 3, X1)."""
        searchable = "" if taken_out else " AND c.active = 1 AND c.tombstoned = 0"
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN")  # one read: the generation and the documents together
            try:
                self._still_generation(conn, library_id, generation)
                rows = conn.execute(
                    f"""SELECT DISTINCT l.tenant_id, c.document_id
                       FROM knowledge_chunks c JOIN knowledge_libraries l ON l.id = c.library_id
                       WHERE c.library_id = ? AND c.document_id IS NOT NULL{searchable}
                       ORDER BY c.document_id""",
                    (library_id,),
                ).fetchall()
            finally:
                self._rollback_or_discard(conn)  # read only: nothing to keep
        return [(str(r[0]), str(r[1])) for r in rows]

    # ------------------------------------------------------------------
    # Chunk CRUD
    # ------------------------------------------------------------------

    def publish_page(
        self,
        library_id: str,
        source_url: str,
        chunks: list[dict[str, Any]],
        *,
        force: bool = False,
        generation: str | None = None,
    ) -> dict[str, Any]:
        """Activate one web page's chunks in ONE transaction (KB-E02).

        The page's old rows and keyword-index rows are removed and the new
        ones written inside one ``BEGIN IMMEDIATE``, the way
        :meth:`publish_document_version` publishes a document: a failure at
        any step rolls the whole page back, so the library holds the old
        version or the new one, never a mix. It used to purge the page in
        its own transaction and then write each chunk in another, counting
        a failed write as a skipped duplicate: a crawl whose writes failed
        ended "completed" with a success toast while the old version was
        already gone.

        Each chunk's id is positional (library, page, ``chunk_index``,
        content hash; KB-E05), so two identical sections on one page are
        two chunks. A page whose stored ``(id, content_hash)`` sequence
        equals the new one is ``unchanged`` and nothing is written.

        *generation* (:meth:`library_generation`) is the library the page
        was admitted for: one deleted since and made again under the same id
        refuses it, as a deleted one does.

        Returns ``{"outcome": "unchanged" | "published", "new_ids": [...],
        "retired_ids": [...], "generation": ...}``. Raises
        :class:`KnowledgeLibraryGone` when the library no longer exists (or
        is another generation), :class:`KnowledgeUrlRefused` for a
        source that is not http(s), :class:`KnowledgeStorageFull` when the
        store is at its quota, and any SQLite error as it is.
        """
        from kazma_core.stores.knowledge_chunker import make_chunk_id

        url = validate_web_url(source_url)
        if not chunks:
            raise ValueError("a page needs at least one chunk")
        prepared: list[dict[str, Any]] = []
        for item in sorted(chunks, key=lambda c: int(c["chunk_index"])):
            content = str(item.get("content") or "")
            digest = str(item.get("content_hash") or hashlib.sha256(content.encode("utf-8")).hexdigest())
            index = int(item["chunk_index"])
            prepared.append({
                **item,
                "content": content,
                "content_hash": digest,
                "chunk_index": index,
                "id": make_chunk_id(library_id, url, digest, index),
            })
        if len({c["chunk_index"] for c in prepared}) != len(prepared):
            raise ValueError("page chunk indices must be unique")
        wanted = [(c["id"], c["content_hash"]) for c in prepared]
        now = _now_iso()
        writer = self._writing_space()
        with self._lock:
            conn = self._get_conn()
            try:
                _fault("begin")
                conn.execute("BEGIN IMMEDIATE")
                held = conn.execute("SELECT tenant_id, created_at FROM knowledge_libraries WHERE id = ?",
                                    (library_id,)).fetchone()
                if held is None:
                    raise KnowledgeLibraryGone(f"knowledge library {library_id!r} no longer exists")
                if generation is not None and str(held[1]) != generation:
                    raise KnowledgeLibraryGone(
                        f"knowledge library {library_id!r} was deleted and made again since the page was added")
                made = str(held[1])
                if writer is not None and (str(held[0] or "") or "default") != writer:
                    # The last line (Spaces S1-13): a page is written only
                    # into a library of the space the work is bound to,
                    # whatever id a caller passed.
                    raise KnowledgeLibraryGone(f"knowledge library {library_id!r} is not this space's")
                _fault("library_checked")
                existing = conn.execute(
                    """SELECT rowid, id, content_hash FROM knowledge_chunks
                       WHERE library_id = ? AND source_url = ?
                       ORDER BY chunk_index""",
                    (library_id, url),
                ).fetchall()
                # The page answered with content: it is on the site, whatever
                # an earlier crawl recorded (page_gone).
                conn.execute("DELETE FROM knowledge_pages_gone WHERE library_id = ? AND source_url = ?",
                             (library_id, url))
                if not force and [(r[1], r[2]) for r in existing] == wanted:
                    conn.execute("COMMIT")
                    return {"outcome": "unchanged", "new_ids": [w[0] for w in wanted], "retired_ids": [],
                            "generation": made}
                # Every chunk-table statement before the keyword index's
                # (_TEXT_BYTES_TRIGGERS): the old rows go, the new ones
                # go in, then their keyword rows.
                conn.executemany("DELETE FROM knowledge_chunks WHERE rowid = ?", [(r[0],) for r in existing])
                _fault("rows_deleted")
                rowids = []
                for n, item in enumerate(prepared):
                    rowids.append(self._insert_chunk_row(conn, item, library_id, url, now))
                    _fault(f"row_inserted:{n}")
                self._fts_delete(conn, [(r[0], r[1]) for r in existing])
                _fault("fts_deleted")
                for n, (rowid, item) in enumerate(zip(rowids, prepared)):
                    self._fts_insert(conn, rowid, item["content"], library_id, url, item["id"])
                    _fault(f"fts_inserted:{n}")
                conn.execute(
                    "UPDATE knowledge_libraries SET chunk_count = "
                    "(SELECT COUNT(*) FROM knowledge_chunks WHERE library_id = ? AND active = 1 "
                    "AND tombstoned = 0), updated_at = ? WHERE id = ?",
                    (library_id, now, library_id),
                )
                _fault("count_updated")
                conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                self._rollback_or_discard(conn)
                if "full" in str(exc).lower():
                    raise KnowledgeStorageFull(
                        "The Knowledge database is at its quota; delete libraries to make room."
                    ) from exc
                raise
            except BaseException:
                self._rollback_or_discard(conn)
                raise
        new_ids = [w[0] for w in wanted]
        retired = [str(r[1]) for r in existing if str(r[1]) not in set(new_ids)]
        return {"outcome": "published", "new_ids": new_ids, "retired_ids": retired,
                "chunks": prepared, "generation": made}

    @staticmethod
    def _insert_chunk_row(conn: sqlite3.Connection, item: dict[str, Any], library_id: str,
                          source_url: str, now: str) -> int:
        content = str(item["content"])
        metadata = item.get("metadata") or {}
        cur = conn.execute(
            """INSERT INTO knowledge_chunks
               (id, library_id, source_url, document_title, section_header,
                chunk_index, content_hash, has_code, char_count, content,
                metadata_json, document_id, version_id, source_sha256,
                active, tombstoned, created_at, publication, index_sequence, withdrawn_sequence)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?)""",
            (
                item["id"],
                library_id,
                source_url,
                item.get("document_title", "") or "",
                item.get("section_header", "") or "",
                int(item["chunk_index"]),
                item["content_hash"],
                1 if item.get("has_code") else 0,
                int(item.get("char_count", len(content))),
                content,
                json.dumps(metadata, ensure_ascii=False, allow_nan=False, sort_keys=True,
                           separators=(",", ":")),
                item.get("document_id"),
                item.get("version_id"),
                item.get("source_sha256") or metadata.get("source_sha256"),
                now,
                str(item.get("publication") or ""),
                int(item.get("index_sequence") or 0),
                int(item.get("withdrawn_sequence") or 0),
            ),
        )
        return int(cur.lastrowid)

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
        space_share: int | None | EllipsisType = ...,
    ) -> dict[str, Any]:
        """Atomically activate one immutable document version in a library.

        New rows and their FTS copies are built in the same SQLite transaction
        that deactivates the prior version. A failed write therefore leaves the
        prior searchable version untouched.

        A version the library does not hold yet is new text: it is admitted
        as a page or a crawl is (:meth:`admit_new_text`, for the document's
        space), and refused with :class:`KnowledgeStorageFull` /
        :class:`KnowledgeSpaceFull` before anything is written. Documents
        checked only their own blob quota, so a space at its Knowledge limit
        kept adding passages. A replay of the version held is never asked;
        nor is *admit* False, which adds nothing.
        A library a delete has closed to new documents refuses every one
        (:class:`KnowledgeLibraryClosing`, :meth:`closed_to_documents`).

        Every row written carries the publication's own token (returned as
        ``publication``): its undo (:meth:`withdraw_document_publication`)
        touches the document only while every searchable row is that
        publication's. A replay of the version held writes nothing and
        returns the token the library holds it under, so the Documents
        record names the rows the library has.

        *sequence* is the publication's place in the document's order (the
        Documents store gives it out, under the document's hold), written on
        every row with the latest withdrawal the library knew of
        (``withdrawn_sequence``); returned as ``sequence`` -- for a replay,
        the order of the publication held. Identical text below the Documents
        record's *minimum_sequence* must be rewritten too. An exact repair
        can supply the recorded token as *restore_publication*. Otherwise
        a physical rewrite gets its own token. *generation*, when given, is the
        library the caller decided for: one deleted or made again since is
        refused inside the transaction (:class:`KnowledgeLibraryGone`,
        nothing written). *space_share*, when given, is the space's limit
        the caller read (:meth:`space_share`) before a hold of its own: no
        other store is read while one is held.
        """
        tenant = str(tenant_id).strip()
        document = str(document_id).strip()
        version = str(version_id).strip()
        digest = str(source_sha256).strip()
        if not all((tenant, library_id, document, version, digest)):
            raise ValueError("tenant, library, document, version, and source hash are required")
        ordered = self._document_chunks_in_scope(chunks, library_id, document, version)
        wanted = [(str(item["id"]), str(item["content_hash"])) for item in ordered]
        if not admit:
            share = None
        elif space_share is ...:
            share = self._space_share(tenant)  # a setting: read before the store lock
        else:
            share = space_share
        now = _now_iso()
        token = restore_publication or uuid.uuid4().hex
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN IMMEDIATE")  # one that fails began nothing of this method's to end
            try:
                library = conn.execute(
                    "SELECT created_at FROM knowledge_libraries WHERE id = ? AND tenant_id = ?",
                    (library_id, tenant),
                ).fetchone()
                if library is None:
                    raise KnowledgeLibraryNotInTenant("knowledge library is unavailable in this tenant")
                made = str(library[0])
                self._still_generation(conn, library_id, generation)
                self._refuse_if_closed(conn, library_id, made)
                existing = conn.execute(
                    """SELECT id, content_hash, publication, index_sequence FROM knowledge_chunks
                       WHERE library_id = ? AND document_id = ? AND version_id = ?
                         AND active = 1 AND tombstoned = 0
                       ORDER BY chunk_index""",
                    (library_id, document, version),
                ).fetchall()
                present = [(row["id"], row["content_hash"]) for row in existing]
                held = {(str(row["publication"] or ""), int(row["index_sequence"] or 0)) for row in existing}
                if present == wanted and len(held) == 1 and next(iter(held))[1] >= minimum_sequence:
                    # A replay: the version held under one publication. Rows of
                    # several (no record could name them all) are written anew.
                    conn.execute("COMMIT")
                    named = held.pop()
                    return {
                        "published": False,
                        "new_ids": [item[0] for item in wanted],
                        "retired_ids": [],
                        "generation": made,
                        # The publication the library holds the version under:
                        # what its record names (one, or none known), and its order.
                        "publication": named[0],
                        "sequence": named[1],
                    }
                if admit:
                    # New text, admitted by what is committed now: no
                    # publication can land between the measure and this one.
                    self._refuse_new_text(conn, tenant, share)
                retired_ids = self._write_document_version_locked(
                    conn, tenant, library_id, document, version, digest, ordered, now, token,
                    sequence=int(sequence))
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)  # anything raised: nothing of it was written
        return {
            "published": True,
            "new_ids": [str(item["id"]) for item in ordered],
            "retired_ids": retired_ids,
            "generation": made,
            "publication": token,
            "sequence": int(sequence),
        }

    @staticmethod
    def _document_chunks_in_scope(chunks: list[dict[str, Any]], library_id: str, document: str,
                                  version: str) -> list[dict[str, Any]]:
        """*chunks* in order, each checked to be of this library, document
        and version (its ``document://`` address too); raises ValueError."""
        source_url = f"document://{document}/{version}"
        ordered = sorted(chunks, key=lambda item: int(item["chunk_index"]))
        if not ordered:
            raise ValueError("at least one document chunk is required")
        if len({int(item["chunk_index"]) for item in ordered}) != len(ordered):
            raise ValueError("document chunk indices must be unique")
        for item in ordered:
            if (
                item.get("library_id") != library_id
                or item.get("source_url") != source_url
                or item.get("document_id") != document
                or item.get("version_id") != version
            ):
                raise ValueError("document chunk scope does not match publication scope")
        return ordered

    def _write_document_version_locked(self, conn: sqlite3.Connection, tenant: str, library_id: str,
                                       document: str, version: str, digest: str,
                                       ordered: list[dict[str, Any]], now: str, token: str,
                                       clear: list[tuple[int, str]] = (), *, sequence: int = 0) -> list[str]:
        """Inside the caller's write transaction: *ordered* (one version of
        the document) becomes what the library holds searchable for the
        document, its rows written with the publication token *token* and
        its order *sequence*; the rows that were searchable are deactivated,
        and the rows of *clear* (``(rowid, publication)``) lose their text as
        an unindex's do. The latest withdrawal any row of the document held
        is carried onto the new rows (``withdrawn_sequence``): the rows of
        the same version an unindex left are replaced here, never the
        evidence that it ran. Returns the ids that were searchable."""
        source_url = f"document://{document}/{version}"
        withdrawn = int(conn.execute(
            "SELECT COALESCE(MAX(withdrawn_sequence), 0) FROM knowledge_chunks WHERE library_id = ? AND document_id = ?",
            (library_id, document),
        ).fetchone()[0] or 0)
        retired = conn.execute(
            """SELECT rowid, id FROM knowledge_chunks
               WHERE library_id = ? AND document_id = ?
                 AND active = 1 AND tombstoned = 0""",
            (library_id, document),
        ).fetchall()
        stale = conn.execute(
            """SELECT rowid, id FROM knowledge_chunks
               WHERE library_id = ? AND document_id = ? AND version_id = ?""",
            (library_id, document, version),
        ).fetchall()
        # Every chunk-table statement before the keyword index's
        # (_TEXT_BYTES_TRIGGERS).
        conn.execute(
            """UPDATE knowledge_chunks SET active = 0
               WHERE library_id = ? AND document_id = ? AND active = 1""",
            (library_id, document),
        )
        conn.execute(
            """DELETE FROM knowledge_chunks
               WHERE library_id = ? AND document_id = ? AND version_id = ?""",
            (library_id, document, version),
        )
        rowids = [
            self._insert_chunk_row(conn, {**item, "document_id": document, "version_id": version,
                                          "source_sha256": digest, "publication": token,
                                          "index_sequence": int(sequence), "withdrawn_sequence": withdrawn},
                                   library_id, source_url, now)
            for item in ordered
        ]
        if clear:
            # By rowid AND token: a rowid the inserts above reused is theirs.
            conn.executemany(f"{_TAKE_OUT_SQL} WHERE rowid = ? AND publication = ?", list(clear))
            self._mark_purge_due(conn)
        self._fts_delete(conn, [(row[0], row[1]) for row in retired])
        self._fts_delete(conn, [(row[0], row[1]) for row in stale])
        for rowid, item in zip(rowids, ordered):
            self._fts_insert(conn, rowid, str(item["content"]), library_id, source_url,
                             str(item["id"]))
        self._count_chunks_locked(conn, library_id, tenant, now)
        return [str(row["id"]) for row in retired]

    @staticmethod
    def _count_chunks_locked(conn: sqlite3.Connection, library_id: str, tenant: str, now: str) -> None:
        """Inside the caller's transaction: the library's searchable count."""
        count_row = conn.execute(
            """SELECT COUNT(*) AS c FROM knowledge_chunks
               WHERE library_id = ? AND active = 1 AND tombstoned = 0""",
            (library_id,),
        ).fetchone()
        conn.execute(
            """UPDATE knowledge_libraries
               SET chunk_count = ?, updated_at = ? WHERE id = ? AND tenant_id = ?""",
            (int(count_row["c"]), now, library_id, tenant),
        )

    def document_state(self, *, tenant_id: str, library_id: str, document_id: str) -> DocumentHeld:
        """What the library holds for one document, read in ONE snapshot
        (:class:`DocumentHeld`): which library of the id exists in the
        document's tenant (``generation``; None: none), the searchable rows
        (ids, versions, publications and their order), the latest unindex
        known (``withdrawn``), the tombstones' ``(version, publication)``
        and the highest order across this tenant's libraries for the
        document (``top``). Read inside the
        document's hold by every decision that changes either store
        (``documents.knowledge``, the index reconcile): a decision is made
        on what holds now, never on a read taken before it (the ninth
        re-check). Ended with a rollback, as :meth:`held_chunk_ids` is."""
        tenant = str(tenant_id).strip()
        document = str(document_id).strip()
        with self._lock:
            conn = self._get_conn()
            snapshot = not conn.in_transaction
            if snapshot:
                conn.execute("BEGIN")  # one read: the library and every row of the document
            try:
                library = conn.execute(
                    "SELECT created_at FROM knowledge_libraries WHERE id = ? AND tenant_id = ?",
                    (library_id, tenant),
                ).fetchone()
                # Only allocation is document-wide. Restore decisions use
                # this library's own publications and withdrawals below.
                top = conn.execute(
                    """SELECT MAX(MAX(index_sequence, withdrawn_sequence))
                       FROM knowledge_chunks WHERE document_id = ? AND library_id IN
                       (SELECT id FROM knowledge_libraries WHERE tenant_id = ?)""",
                    (document, tenant),
                ).fetchone()[0]
                rows = conn.execute(
                    """SELECT id, version_id, publication, index_sequence, withdrawn_sequence,
                              active = 1 AND tombstoned = 0, tombstoned
                       FROM knowledge_chunks WHERE library_id = ? AND document_id = ?""",
                    (library_id, document),
                ).fetchall()
            finally:
                if snapshot:  # read only: ended without a commit that could fail and stay open
                    self._rollback_or_discard(conn)
        searchable = [row for row in rows if row[5]]
        return DocumentHeld(
            generation=str(library[0]) if library is not None else None,
            searchable=frozenset(str(row[0]) for row in searchable),
            versions=frozenset(str(row[1] or "") for row in searchable),
            publications=frozenset(str(row[2] or "") for row in searchable),
            sequences=frozenset(int(row[3] or 0) for row in searchable),
            withdrawn=max((int(row[4] or 0) for row in rows), default=0),
            tombstones=frozenset((str(row[1] or ""), str(row[2] or "")) for row in rows if row[6]),
            top=int(top or 0),
        )

    def _held_version(self, library_id: str, document: str, version: str) -> list[tuple[str, str]]:
        """The ``(id, content_hash)`` rows the library holds searchable for
        one document version, in order: what a replay of it publishes."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT id, content_hash FROM knowledge_chunks
                   WHERE library_id = ? AND document_id = ? AND version_id = ?
                     AND active = 1 AND tombstoned = 0
                   ORDER BY chunk_index""",
                (library_id, document, version),
            ).fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def unindex_document(
        self, *, tenant_id: str, library_id: str, document_id: str,
        generation: str | None = None, sequence: int = 0,
    ) -> list[str]:
        """Take one tenant-owned document out of the library: every version.

        *generation* (:meth:`library_generation`), when given, is the library
        the unindex was asked for, checked inside the transaction that
        writes (:meth:`_still_generation`, raises
        :class:`KnowledgeLibraryGone`, nothing written): a library delete
        paused after its documents lookup, the library deleted and made
        again with the document indexed into it meanwhile, took the new
        library's chunks out by its id (recheck 3, X1).

        Its rows stay as tombstones -- ids, version, hashes and flags, the
        identifiers a re-index and the documents reconcile match on -- and
        their text goes in the same transaction: content, metadata, title
        and section emptied, the keyword rows deleted and their words owed a
        purge from the index's segments (the maintenance pass finishes it,
        :meth:`finish_pending_purge`). An unindex used to flip the flags and
        keep every version's whole text, so each document added and taken
        out left all of it in knowledge.db. *sequence* is the unindex's
        place in the document's order (the Documents store gives it out,
        under the document's hold), written on every row it takes out as
        both their order and the latest withdrawal: what a reconcile orders
        a mixed-age restore by. Returns the ids that were searchable (their
        vectors are removed by the caller)."""
        tenant = str(tenant_id).strip()
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN IMMEDIATE")  # one that fails began nothing of this method's to end
            try:
                library = conn.execute(
                    "SELECT 1 FROM knowledge_libraries WHERE id = ? AND tenant_id = ?",
                    (library_id, tenant),
                ).fetchone()
                if library is None:
                    raise KnowledgeLibraryNotInTenant("knowledge library is unavailable in this tenant")
                self._still_generation(conn, library_id, generation)
                identifiers = self._take_document_out_locked(conn, tenant, library_id, document_id,
                                                             withdrawal=int(sequence))
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)  # anything raised: nothing was taken out
        return identifiers

    def _take_document_out_locked(self, conn: sqlite3.Connection, tenant: str, library_id: str,
                                  document_id: str, *, publication: str | None = None,
                                  withdrawal: int = 0) -> list[str]:
        """Inside the caller's write transaction: the document's rows leave
        retrieval as an unindex takes them (:meth:`unindex_document`) --
        every row of the document in the library, or with *publication* only
        the rows that publication wrote. *withdrawal* (an unindex's order)
        is written on every row taken out. Returns the ids that were
        searchable."""
        scope, params = " AND library_id = ? AND document_id = ?", [library_id, document_id]
        if publication is not None:
            scope, params = scope + " AND publication = ?", [*params, publication]
        rows = conn.execute(
            f"SELECT rowid, id FROM knowledge_chunks WHERE active = 1 AND tombstoned = 0{scope}", params,
        ).fetchall()
        # Every row of the document, superseded versions too: their keyword
        # rows (if any are left) and their text.
        every = conn.execute(f"SELECT rowid, id FROM knowledge_chunks WHERE 1 = 1{scope}", params).fetchall()
        self._fts_delete(conn, [(row[0], row[1]) for row in every])
        conn.execute(f"{_TAKE_OUT_SQL} WHERE 1 = 1{scope}", params)
        if withdrawal > 0:
            conn.execute(f"UPDATE knowledge_chunks SET index_sequence = ?, withdrawn_sequence = ? WHERE 1 = 1{scope}",
                         [withdrawal, withdrawal, *params])
        if every:
            self._mark_purge_due(conn)
        self._count_chunks_locked(conn, library_id, tenant, _now_iso())
        return [str(row["id"]) for row in rows]

    def withdraw_document_publication(
        self, *, tenant_id: str, library_id: str, document_id: str, generation: str, publication: str,
        restore: list[dict[str, Any]] | None = None, whole_document: bool = False,
        restore_publication: str = "", restore_sequence: int = 0,
    ) -> dict[str, Any]:
        """Undo one document publication whose Documents record failed
        (``documents.knowledge``), in ONE write transaction, only while it
        is still what the library holds for the document: the library is
        the one made at *generation* (in the document's tenant) and every
        searchable row of the document carries *publication*, the token
        :meth:`publish_document_version` returned. A publication made since
        -- of the same version too, whose chunk ids are the same -- or a
        library deleted or made again is never touched: nothing is written
        (``withdrawn`` False). The undo used to put back the cached previous
        version, or take the document out by its id, whatever happened
        meanwhile: an unindex was undone, a library made again took the old
        text, and a newer publication was erased (the seventh re-check,
        Part 1).

        Then *restore* -- the chunks the publication replaced, which the
        Documents store still records -- are searchable again under
        *restore_publication* (the publication that record names, and its
        order *restore_sequence*) and the publication's rows lose their
        text; with no *restore*, the
        publication's rows are taken out, or every row of the document when
        *whole_document* (the Documents store records it nowhere here).

        Returns ``{"withdrawn", "retired_ids", "restored", "generation"}``:
        the ids no longer searchable (the caller drops their vectors) and the
        chunks put back (the caller embeds them)."""
        tenant = str(tenant_id).strip()
        document = str(document_id).strip()
        token = str(publication).strip()
        if not (tenant and document and token):
            raise ValueError("tenant, document and publication are required")
        ordered: list[dict[str, Any]] = []
        if restore:
            version = str(restore[0].get("version_id") or "").strip()
            digest = str(restore[0].get("source_sha256") or "").strip()
            if not (version and digest):
                raise ValueError("the version put back needs its id and source hash")
            ordered = self._document_chunks_in_scope(restore, library_id, document, version)
        untouched = {"withdrawn": False, "retired_ids": [], "restored": [], "generation": generation}
        now = _now_iso()
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN IMMEDIATE")  # one that fails began nothing of this method's to end
            try:
                library = conn.execute(
                    "SELECT created_at FROM knowledge_libraries WHERE id = ? AND tenant_id = ?",
                    (library_id, tenant),
                ).fetchone()
                held = conn.execute(
                    """SELECT rowid, publication FROM knowledge_chunks
                       WHERE library_id = ? AND document_id = ? AND active = 1 AND tombstoned = 0""",
                    (library_id, document),
                ).fetchall()
                if (library is None or str(library[0]) != str(generation) or not held
                        or any(str(row[1]) != token for row in held)):
                    return untouched  # not that publication's any more: nothing is ours to undo
                if ordered:
                    retired = self._write_document_version_locked(
                        conn, tenant, library_id, document, version, digest, ordered, now,
                        str(restore_publication or ""), clear=[(int(row[0]), token) for row in held],
                        sequence=int(restore_sequence))
                else:
                    retired = self._take_document_out_locked(
                        conn, tenant, library_id, document, publication=None if whole_document else token)
                conn.execute("COMMIT")
            finally:
                self._rollback_or_discard(conn)  # refused or failed: nothing was undone
        restored = [{**item, "document_id": document} for item in ordered]
        return {"withdrawn": True, "retired_ids": retired, "restored": restored, "generation": generation}

    def upsert_chunk(self, chunk: dict[str, Any]) -> bool:
        """Write ONE chunk row + its keyword-index row (tests and tools that
        hand-build a library; a crawl publishes whole pages through
        :meth:`publish_page`, ``tests/test_knowledge_publication.py``).

        Dedup: if ``(library_id, source_url, chunk_index)`` already exists
        with the same ``content_hash`` this is a no-op (returns ``False``);
        a changed chunk at that position replaces the old one. It never
        deletes a row at another position (KB-E05: the old code deleted any
        row owning the same id, which was the earlier identical section of
        the same page) -- an id another position holds is refused by the
        primary key. Returns ``True`` if a new/changed row was written.
        """
        library_id = chunk["library_id"]
        source_url = chunk["source_url"]
        chunk_index = int(chunk["chunk_index"])
        content_hash = chunk["content_hash"]
        now = _now_iso()

        with self._lock:
            conn = self._get_conn()
            existing = conn.execute(
                "SELECT rowid, id, content_hash FROM knowledge_chunks "
                "WHERE library_id = ? AND source_url = ? AND chunk_index = ?",
                (library_id, source_url, chunk_index),
            ).fetchone()
            if existing and existing["content_hash"] == content_hash:
                return False  # unchanged — skip

            if chunk.get("id"):
                chunk_id = chunk["id"]
            else:
                from kazma_core.stores.knowledge_chunker import make_chunk_id

                chunk_id = make_chunk_id(library_id, source_url, content_hash, chunk_index)
            try:
                conn.execute("BEGIN")
                if existing:
                    self._fts_delete(conn, [(existing[0], existing[1])])
                    conn.execute("DELETE FROM knowledge_chunks WHERE rowid = ?", (existing[0],))
                rowid = self._insert_chunk_row(conn, {**chunk, "id": chunk_id}, library_id,
                                               source_url, now)
                self._fts_insert(conn, rowid, str(chunk["content"]), library_id, source_url, chunk_id)
                conn.execute("COMMIT")
            except Exception:
                self._rollback_or_discard(conn)
                raise
        return True

    def list_chunks(
        self,
        library_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
        include_inactive: bool = False,
        tenant_id: str | None = None,
        chunk_id: str | None = None,
    ) -> list[dict[str, Any]]:
        active_clause = "" if include_inactive else " AND active = 1 AND tombstoned = 0"
        params: list[Any] = [library_id]
        if tenant_id is not None:
            if not tenant_id.strip():
                raise ValueError("tenant_id must not be empty")
            active_clause += (" AND EXISTS (SELECT 1 FROM knowledge_libraries l "
                              "WHERE l.id = knowledge_chunks.library_id AND l.tenant_id = ? AND l.archived = 0)")
            params.append(tenant_id)
        if chunk_id is not None:
            active_clause += " AND id = ?"
            params.append(chunk_id)
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT id, library_id, source_url, document_title, section_header,
                          chunk_index, content_hash, has_code, char_count, content,
                          metadata_json, document_id, version_id, source_sha256,
                          active, tombstoned, created_at
                   FROM knowledge_chunks WHERE library_id = ?"""
                + active_clause
                + """
                   ORDER BY source_url, chunk_index
                   LIMIT ? OFFSET ?""",
                (*params, max(1, int(limit)), max(0, int(offset))),
            ).fetchall()
        return [self._chunk_row_to_dict(r) for r in rows]

    def get_chunks_by_ids(
        self, chunk_ids: list[str], *, include_inactive: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Fetch full chunk rows for a set of IDs. Used at retrieval time to
        join RRF-ranked IDs back to full content + provenance."""
        if not chunk_ids:
            return {}
        # Bind a variable number of IDs safely.
        placeholders = ",".join("?" for _ in chunk_ids)
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"""SELECT id, library_id, source_url, document_title, section_header,
                           chunk_index, content_hash, has_code, char_count, content,
                           metadata_json, document_id, version_id, source_sha256,
                           active, tombstoned, created_at
                    FROM knowledge_chunks WHERE id IN ({placeholders})
                    {" " if include_inactive else "AND active = 1 AND tombstoned = 0"}""",
                tuple(chunk_ids),
            ).fetchall()
        return {r["id"]: self._chunk_row_to_dict(r) for r in rows}

    def get_document_chunks(
        self,
        *,
        tenant_id: str,
        library_id: str,
        document_id: str,
        version_id: str | None = None,
        include_history: bool = False,
    ) -> list[dict[str, Any]]:
        """Return citation rows for an explicitly scoped document/version."""
        if self.get_library_for_tenant(library_id, tenant_id) is None:
            raise KnowledgeLibraryNotInTenant("knowledge library is unavailable in this tenant")
        clauses = ["library_id = ?", "document_id = ?"]
        params: list[Any] = [library_id, document_id]
        if version_id is not None:
            clauses.append("version_id = ?")
            params.append(version_id)
        if not include_history:
            clauses.extend(["active = 1", "tombstoned = 0"])
        with self._lock:
            rows = self._get_conn().execute(
                f"""SELECT id, library_id, source_url, document_title, section_header,
                           chunk_index, content_hash, has_code, char_count, content,
                           metadata_json, document_id, version_id, source_sha256,
                           active, tombstoned, created_at, publication, index_sequence
                    FROM knowledge_chunks WHERE {' AND '.join(clauses)}
                    ORDER BY version_id, chunk_index""",
                params,
            ).fetchall()
        return [self._chunk_row_to_dict(row) for row in rows]

    def list_document_libraries(
        self,
        *,
        tenant_id: str,
        document_id: str,
    ) -> tuple[str, ...]:
        """List tenant-owned libraries with active chunks for a document."""
        tenant = str(tenant_id).strip()
        document = str(document_id).strip()
        if not tenant or not document:
            raise ValueError("tenant_id and document_id are required")
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT DISTINCT c.library_id
                   FROM knowledge_chunks c
                   JOIN knowledge_libraries l ON l.id = c.library_id
                   WHERE l.tenant_id = ? AND c.document_id = ?
                     AND c.active = 1 AND c.tombstoned = 0
                   ORDER BY c.library_id""",
                (tenant, document),
            ).fetchall()
        return tuple(row["library_id"] for row in rows)

    def document_index_entries(self) -> set[tuple[str, str, str, str]]:
        """Every ``(tenant, library, document, version)`` a library holds
        active chunks for: the knowledge side of the documents index
        reconcile (``DocumentIngestionService.reconcile_index``)."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT DISTINCT l.tenant_id, c.library_id, c.document_id, c.version_id
                   FROM knowledge_chunks c
                   JOIN knowledge_libraries l ON l.id = c.library_id
                   WHERE c.document_id IS NOT NULL AND c.active = 1 AND c.tombstoned = 0"""
            ).fetchall()
        return {
            (str(r["tenant_id"]), str(r["library_id"]), str(r["document_id"]), str(r["version_id"] or ""))
            for r in rows
        }

    def document_index_chunk_ids(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """The searchable chunk ids of every document version a library
        holds, by ``(tenant, library, document, version)``: compared by the
        index reconcile with the chunks the Documents store records for the
        version (a failed publication with other chunk sizes left other
        chunks under the same version; the eighth re-check)."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT l.tenant_id, c.library_id, c.document_id, c.version_id, c.id
                   FROM knowledge_chunks c
                   JOIN knowledge_libraries l ON l.id = c.library_id
                   WHERE c.document_id IS NOT NULL AND c.active = 1 AND c.tombstoned = 0"""
            ).fetchall()
        found: dict[tuple[str, str, str, str], set[str]] = {}
        for tenant, library, document, version, chunk in rows:
            found.setdefault((str(tenant), str(library), str(document), str(version or "")), set()).add(str(chunk))
        return {entry: frozenset(chunks) for entry, chunks in found.items()}

    def document_index_publications(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """The publications every document version a library holds is
        searchable under, by ``(tenant, library, document, version)``:
        compared by the index reconcile with the one the Documents record
        names (the ninth re-check: equal ids under another publication read
        as agreement)."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT l.tenant_id, c.library_id, c.document_id, c.version_id, c.publication
                   FROM knowledge_chunks c
                   JOIN knowledge_libraries l ON l.id = c.library_id
                   WHERE c.document_id IS NOT NULL AND c.active = 1 AND c.tombstoned = 0"""
            ).fetchall()
        found: dict[tuple[str, str, str, str], set[str]] = {}
        for tenant, library, document, version, publication in rows:
            found.setdefault((str(tenant), str(library), str(document), str(version or "")),
                             set()).add(str(publication or ""))
        return {entry: frozenset(named) for entry, named in found.items()}

    def existing_hashes(self, library_id: str) -> dict[str, str]:
        """Map ``content_hash -> chunk_id`` for all chunks in a library.

        The ingest pipeline uses this to skip unchanged pages on re-ingest
        without re-reading every chunk's content.
        """
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT content_hash, id FROM knowledge_chunks
                   WHERE library_id = ? AND active = 1 AND tombstoned = 0""",
                (library_id,),
            ).fetchall()
        return {r["content_hash"]: r["id"] for r in rows}

    def delete_chunks_for_source(self, library_id: str, source_url: str) -> int:
        """Remove all chunks belonging to one URL (an explicit purge)."""
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                rows = conn.execute(
                    "SELECT rowid, id FROM knowledge_chunks WHERE library_id = ? AND source_url = ?",
                    (library_id, source_url),
                ).fetchall()
                self._fts_delete(conn, [(r[0], r[1]) for r in rows])
                conn.executemany("DELETE FROM knowledge_chunks WHERE rowid = ?", [(r[0],) for r in rows])
                conn.execute("COMMIT")
                return len(rows)
            except Exception:
                self._rollback_or_discard(conn)
                raise

    def library_space(self, library_id: str) -> str | None:
        """The space a library belongs to, whoever asks, or None when there
        is no such library. For Kazma's own work on a library it was handed
        by id (a crawl resumed after a restart), which then runs in that
        space; anything that answers a request uses :meth:`get_library`."""
        with self._lock:
            row = self._get_conn().execute(
                "SELECT tenant_id FROM knowledge_libraries WHERE id = ?", (library_id,)
            ).fetchone()
        return (str(row[0] or "") or "default") if row is not None else None

    def all_library_ids(self) -> list[str]:
        """Every library of every tenant, oldest first.

        For system maintenance only (the meaning-vector backfill runs with no
        tenant bound); anything that answers a request uses
        :meth:`list_libraries`, which scopes to the caller's tenant.
        """
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                "SELECT id FROM knowledge_libraries ORDER BY created_at"
            ).fetchall()
        return [str(r["id"]) for r in rows]

    def libraries_by_last_check(self) -> list[str]:
        """Every library of every tenant, the one the repair sweep measured
        longest ago first (never measured first, then oldest made): the
        order a pass measures them in, so a pass that runs out of time
        starts the next one where it stopped. For system maintenance only."""
        with self._lock:
            rows = self._get_conn().execute(
                """SELECT l.id FROM knowledge_libraries l
                   LEFT JOIN knowledge_vector_status s ON s.library_id = l.id
                   ORDER BY (s.checked_at IS NOT NULL), s.checked_at, l.created_at"""
            ).fetchall()
        return [str(r[0]) for r in rows]

    def count_chunks(self, library_id: str) -> int:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                """SELECT COUNT(*) AS c FROM knowledge_chunks
                   WHERE library_id = ? AND active = 1 AND tombstoned = 0""",
                (library_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    # ── FTS5 lexical search (BM25) ───────────────────────────────────────

    def fts_search(
        self,
        query: str,
        library_id: str,
        *,
        limit: int = 20,
        document_id: str | None = None,
    ) -> list[tuple[str, float]]:
        """Run a BM25 lexical search scoped to one library.

        Returns a list of ``(chunk_id, bm25_score)`` tuples.  FTS5 bm25()
        returns negative scores (more negative = more relevant); we keep the
        sign so the RRF blender sorts L3 ascending (matches adapter.py).

        A query FTS5 cannot parse returns nothing (logged at DEBUG): the
        query's own words. A failing index -- missing, locked, corrupt --
        raises :class:`KnowledgeKeywordSearchFailed`, logged at WARNING and
        recorded in :attr:`fts_problem` for health (KB-E11). It used to
        return nothing, and a search whose only layer had failed answered
        "no matches": the failure stayed in the log and the health flag,
        which the next good query of any library cleared.
        """
        if not query or not query.strip():
            return []
        # Build an OR'd MATCH phrase from whitespace tokens so a multi-word
        # query matches docs containing any term (BM25 still ranks).
        # Strip FTS5 operators / punctuation that zero out the lexical layer.
        def _tokens(value: str) -> list[str]:
            out: list[str] = []
            for raw in value.strip().split():
                cleaned = re.sub(r'[^\w\-]+', " ", raw, flags=re.UNICODE).strip()
                for part in cleaned.split():
                    if len(part) >= 2 and part.lower() not in {"or", "and", "not", "near"}:
                        # Quote tokens so colons/hyphens inside don't break FTS5.
                        safe = part.replace('"', "")
                        if safe:
                            out.append(safe)
            return out

        # Two halves, OR'd, both ranked by the same bm25 call: the raw terms
        # against ``content`` so an exact match still scores, and the
        # search-normalized terms against ``folded`` so Arabic orthographic
        # variants match at all. The fold MUST be the same function used at
        # index time — a fold applied to only one side is worse than no fold.
        terms = [f'content : "{t}"' for t in _tokens(query)]
        terms += [f'folded : "{t}"' for t in _tokens(_fold(query))]
        if not terms:
            return []
        match_expr = " OR ".join(dict.fromkeys(terms))
        with self._lock:
            conn = self._get_conn()
            try:
                if document_id is None:
                    rows = conn.execute(
                        """SELECT chunk_id, bm25(knowledge_chunks_fts) AS score
                           FROM knowledge_chunks_fts
                           WHERE knowledge_chunks_fts MATCH ?
                             AND library_id = ?
                           ORDER BY score
                           LIMIT ?""",
                        (match_expr, library_id, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """SELECT knowledge_chunks_fts.chunk_id,
                                  bm25(knowledge_chunks_fts) AS score
                           FROM knowledge_chunks_fts
                           JOIN knowledge_chunks AS c
                             ON c.id = knowledge_chunks_fts.chunk_id
                           WHERE knowledge_chunks_fts MATCH ?
                             AND knowledge_chunks_fts.library_id = ?
                             AND c.document_id = ?
                             AND c.active = 1 AND c.tombstoned = 0
                           ORDER BY score
                           LIMIT ?""",
                        (match_expr, library_id, document_id, int(limit)),
                    ).fetchall()
            except sqlite3.DatabaseError as exc:  # OperationalError too; a corrupt index
                if isinstance(exc, sqlite3.OperationalError) and _is_fts_syntax_error(exc):
                    logger.debug("[KnowledgeStore] FTS5 query could not be parsed (%s): %s", query, exc)
                    return []
                if self.fts_problem != str(exc):
                    logger.warning("[KnowledgeStore] keyword index failed: %s", exc)
                self.fts_problem = str(exc)
                raise KnowledgeKeywordSearchFailed(
                    f"the keyword index could not be read ({type(exc).__name__})") from exc
        if self.fts_problem is not None:
            logger.info("[KnowledgeStore] keyword index answers again")
            self.fts_problem = None
        out: list[tuple[str, float]] = []
        for r in rows:
            chunk_id = r["chunk_id"] if isinstance(r, sqlite3.Row) else r[0]
            score = r["score"] if isinstance(r, sqlite3.Row) else r[1]
            out.append((chunk_id, float(score)))
        return out

    def fts_coverage(self) -> dict[str, Any]:
        """Whether the keyword index matches the searchable chunks (KB-E11):
        ``chunks`` searchable, ``indexed`` index rows, ``missing`` chunks
        with no index row, ``stale`` index rows with no chunk behind them.
        ``ok`` False with ``error`` when the index cannot be read."""
        with self._lock:
            conn = self._get_conn()
            try:
                chunks = conn.execute(
                    "SELECT COUNT(*) FROM knowledge_chunks WHERE active = 1 AND tombstoned = 0"
                ).fetchone()[0]
                indexed = conn.execute("SELECT COUNT(*) FROM knowledge_chunks_fts").fetchone()[0]
                missing = conn.execute(
                    "SELECT COUNT(*) FROM knowledge_chunks c WHERE c.active = 1 AND c.tombstoned = 0 "
                    "AND NOT EXISTS (SELECT 1 FROM knowledge_chunks_fts f WHERE f.rowid = c.rowid "
                    "AND f.chunk_id = c.id)"
                ).fetchone()[0]
            except sqlite3.DatabaseError as exc:
                return {"ok": False, "error": str(exc), "chunks": 0, "indexed": 0,
                        "missing": 0, "stale": 0}
        stale = max(0, int(indexed) - (int(chunks) - int(missing)))
        return {"ok": missing == 0 and stale == 0, "error": "", "chunks": int(chunks),
                "indexed": int(indexed), "missing": int(missing), "stale": stale}

    def rebuild_fts(self, *, reason: str = "requested") -> int | None:
        """Rebuild the keyword index from the chunks (repair, KB-E11)."""
        with self._lock:
            return self._rebuild_fts_locked(self._get_conn(), reason=reason)

    # ── storage quota (KB-E10) ───────────────────────────────────────────

    def storage_status(self) -> dict[str, Any]:
        """The store's own size: ``used_bytes`` (pages holding data),
        ``file_bytes``, ``free_bytes`` (freed pages a compaction returns),
        ``quota_bytes`` and ``full`` -- no room for a new crawl."""
        with self._lock:
            return self._storage_status(self._get_conn())

    @staticmethod
    def _storage_status(conn: sqlite3.Connection) -> dict[str, Any]:
        """:meth:`storage_status` on *conn*, under the store lock."""
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
        used = (pages - free) * page_size
        headroom = min(_ADMISSION_HEADROOM_BYTES, _MAX_KNOWLEDGE_BYTES // 10)
        return {"used_bytes": used, "file_bytes": pages * page_size, "free_bytes": free * page_size,
                "quota_bytes": _MAX_KNOWLEDGE_BYTES, "full": used + headroom > _MAX_KNOWLEDGE_BYTES}

    def ensure_capacity(self, library_id: str | None = None) -> None:
        """Refuse new work when the store is at its quota (raises
        :class:`KnowledgeStorageFull`), or when *library_id* names a library
        that does not exist yet and the install holds its
        :func:`library_ceiling` (raises :class:`KnowledgeLibraryLimit`), or
        its space holds its own limit of libraries (raises
        :class:`KnowledgeSpaceLibraryLimit`): asked before anything is
        fetched. :meth:`create_library` counts again when it writes."""
        self.admit_new_text()
        if library_id is None:
            return
        lib_id = self.library_id_for(library_id)
        space = self._current_tenant()
        space_limit = self._space_library_limit(space)
        with self._lock:
            conn = self._get_conn()
            exists = conn.execute("SELECT 1 FROM knowledge_libraries WHERE id = ?", (lib_id,)).fetchone()
            held = conn.execute("SELECT COUNT(*) FROM knowledge_libraries").fetchone()[0]
            own = self._space_holds(conn, space) if space_limit is not None else 0
        if exists is not None:
            return
        ceiling = library_ceiling()
        if held >= ceiling:
            raise KnowledgeLibraryLimit(ceiling)
        if space_limit is not None and own >= space_limit:
            raise KnowledgeSpaceLibraryLimit(space_limit)

    @staticmethod
    def _space_library_limit(space: str) -> int | None:
        """The most libraries *space* may hold (``space_limits.library_limit``),
        or None while Spaces is not enforced: nothing is read, and the
        install's ceiling alone holds, as before. Blocking (the identity
        store): asked before the store lock is taken."""
        from kazma_core.spaces.space_limits import library_limit

        return library_limit(space)

    @staticmethod
    def _space_holds(conn: sqlite3.Connection, space: str) -> int:
        """How many libraries *space* holds, archived ones too: each keeps
        its vector collection. Under the store lock."""
        return int(conn.execute("SELECT COUNT(*) FROM knowledge_libraries WHERE tenant_id = ?",
                                (space,)).fetchone()[0])

    def space_library_count(self, space_id: str) -> int:
        """How many libraries *space_id* holds, for the admin's page
        (``space_limits.usage_of``). Blocking."""
        with self._lock:
            return self._space_holds(self._get_conn(), space_id)

    def admit_new_text(self, space: str | None = None) -> None:
        """The one admission rule for new text in the Knowledge Library --
        a page, a crawl, a document version: refused (raises
        :class:`KnowledgeStorageFull`) when the store is at its quota, and
        :class:`KnowledgeSpaceFull` when Spaces is enforced and the space's
        libraries hold its knowledge limit (*space*, else the bound one).
        Asked before anything is fetched or written, by what is committed
        at that moment (:meth:`_refuse_new_text`); a document version asks
        it again inside the transaction that publishes it. Replays, removals
        and reads never ask. Blocking."""
        from kazma_core.spaces.scope import spaces_enforced

        space = (space or self._current_tenant()) if spaces_enforced() else space
        share = self._space_share(space) if space is not None else None
        with self._lock:
            self._refuse_new_text(self._get_conn(), space, share)

    def space_share(self, space: str) -> int | None:
        """*space*'s knowledge limit, as :meth:`publish_document_version`
        admits new text by (:meth:`_space_share`). Blocking: read it before
        any lock or hold is taken."""
        return self._space_share(str(space).strip())

    @staticmethod
    def _space_share(space: str) -> int | None:
        """*space*'s knowledge limit (its own, Spaces S2-08:
        ``spaces.space_limits``, :data:`_SPACE_QUOTA_BYTES` by default), or
        None while Spaces is not enforced. Blocking (the identity store):
        read before the store lock is taken."""
        from kazma_core.spaces.scope import spaces_enforced

        if not spaces_enforced():
            return None
        from kazma_core.spaces.space_limits import knowledge_bytes

        return knowledge_bytes(space, _SPACE_QUOTA_BYTES)

    def _refuse_new_text(self, conn: sqlite3.Connection, space: str | None, share: int | None) -> None:
        """Under the store lock, inside the caller's transaction when it has
        one: raise when the store is at its quota or *space* holds its
        *share* -- both read from what is committed now (the space's
        libraries' ``text_bytes``, :data:`_TEXT_BYTES_TRIGGERS`)."""
        if self._storage_status(conn)["full"]:
            raise KnowledgeStorageFull(
                "The Knowledge Library is at its storage quota; delete libraries you no "
                "longer need to make room."
            )
        if share is not None and space is not None and self._space_text_bytes(conn, space) >= share:
            raise KnowledgeSpaceFull(
                "This space's Knowledge libraries are at their share of the storage; delete a "
                "library you no longer need to make room."
            )

    @staticmethod
    def _space_text_bytes(conn: sqlite3.Connection, space: str) -> int:
        """The bytes of *space*'s libraries' searchable chunks, as the
        database counts them (:data:`_TEXT_BYTES_TRIGGERS`): one row per
        library, never a scan of the chunks."""
        row = conn.execute("SELECT COALESCE(SUM(text_bytes), 0) FROM knowledge_libraries WHERE tenant_id = ?",
                           (space,)).fetchone()
        return int(row[0] or 0)

    @staticmethod
    def _writing_space() -> str | None:
        """The space a write must stay in: the bound one once Spaces is
        enforced, else None (no check: as before Spaces). Work bound to no
        space -- maintenance -- writes nothing of a space's, and is not held
        here."""
        from kazma_core.spaces.scope import current_scope, spaces_enforced

        if not spaces_enforced():
            return None
        bound = current_scope()
        return bound.space_id if bound is not None else None

    def space_used_bytes(self, space_id: str) -> int:
        """The text one space's libraries hold: the bytes of their active
        chunks (Spaces S1-13), as committed now. Blocking.

        Read on a read connection of its own, never under the store lock
        (S1-13 review: a measure under it stalled every Knowledge call), from
        the libraries' own counts (:data:`_TEXT_BYTES_TRIGGERS`), so it is
        never a stale measure. The quota is an admission check, as the
        install's own is: a crawl admitted under it may carry its space past
        it by what it publishes; the next one is refused.
        """
        from kazma_core.db.sqlite_session import connect_read_only

        conn = connect_read_only(self._db_path, timeout=10)
        try:
            return self._space_text_bytes(conn, space_id)
        finally:
            conn.close()

    def compact(self) -> dict[str, Any]:
        """Return freed pages to the file system (incremental vacuum).

        Never ``VACUUM``: it renumbers the rowids the keyword index is keyed
        by. A store created before incremental vacuum was set reports
        ``compactable: False``; its freed pages are still reused by new
        writes and do not count against the quota.
        """
        with self._lock:
            conn = self._get_conn()
            mode = conn.execute("PRAGMA auto_vacuum").fetchone()[0]
            free = conn.execute("PRAGMA freelist_count").fetchone()[0]
            if mode != 2:
                return {"compactable": False, "freed_pages": 0}
            if free:
                conn.execute("PRAGMA incremental_vacuum")
            return {"compactable": True, "freed_pages": int(free)}

    # ── meaning-search coverage, written by the repair sweep (KB-E03) ───

    def set_vector_status(self, library_id: str, *, identity: str, chunks: int, covered: int,
                          state: str, error: str = "", store_id: str = "") -> None:
        """Record what the repair sweep measured, and on which vector store
        (``store_id``: a record is shown only for the store it measured)."""
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """INSERT INTO knowledge_vector_status
                   (library_id, identity, chunks, covered, state, error, checked_at, store_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(library_id) DO UPDATE SET identity = excluded.identity,
                     chunks = excluded.chunks, covered = excluded.covered, state = excluded.state,
                     error = excluded.error, checked_at = excluded.checked_at,
                     store_id = excluded.store_id""",
                (library_id, identity, int(chunks), int(covered), state, error[:500], _now_iso(), store_id),
            )

    def vector_status(self, library_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._get_conn().execute(
                "SELECT identity, chunks, covered, state, error, checked_at, store_id "
                "FROM knowledge_vector_status WHERE library_id = ?",
                (library_id,),
            ).fetchone()
        if row is None:
            return None
        return {"identity": row[0], "chunks": int(row[1]), "covered": int(row[2]),
                "state": row[3], "error": row[4], "checked_at": row[5], "store_id": row[6] or ""}

    # ------------------------------------------------------------------
    # Marshalling
    # ------------------------------------------------------------------

    @staticmethod
    def _library_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "seed_url": row["seed_url"],
            "auto_inject": bool(row["auto_inject"]),
            "archived": bool(row["archived"]) if "archived" in keys else False,
            "chunk_count": int(row["chunk_count"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "tenant_id": row["tenant_id"] if "tenant_id" in keys else "default",
        }

    @staticmethod
    def _chunk_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        metadata = (
            json.loads(row["metadata_json"])
            if "metadata_json" in keys and row["metadata_json"]
            else {}
        )
        return {
            "id": row["id"],
            "library_id": row["library_id"],
            "source_url": row["source_url"],
            "document_title": row["document_title"],
            "section_header": row["section_header"],
            "chunk_index": int(row["chunk_index"]),
            "content_hash": row["content_hash"],
            "has_code": bool(row["has_code"]),
            "char_count": int(row["char_count"]),
            "content": row["content"],
            "metadata": metadata,
            "document_id": row["document_id"] if "document_id" in keys else None,
            "version_id": row["version_id"] if "version_id" in keys else None,
            "source_sha256": row["source_sha256"] if "source_sha256" in keys else None,
            "active": bool(row["active"]) if "active" in keys else True,
            "tombstoned": bool(row["tombstoned"]) if "tombstoned" in keys else False,
            "created_at": row["created_at"],
            **({"publication": str(later_column(row, "publication") or "")} if "publication" in keys else {}),
            **({"index_sequence": int(later_column(row, "index_sequence") or 0)} if "index_sequence" in keys else {}),
        }

    def close(self) -> None:
        """Close the connection, holding the store lock (KB-E13): a close
        while another thread's statement was live freed SQLite's handle
        under it -- AGENTS.md §8's use-after-free. A later call reopens."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


# ══════════════════════════════════════════════════════════════════════════
# Moving an older layout in (KB-E10, KB-E01)
# ══════════════════════════════════════════════════════════════════════════

#: The columns copied from an older Knowledge layout, by name: the store's
#: own schema decides every other column (KB-E01 -- the migration importer
#: once created the tables with its own, different columns, and a fresh
#: target could no longer open its Knowledge Library).
_LIBRARY_COLUMNS = ("id", "name", "description", "seed_url", "auto_inject", "archived",
                    "chunk_count", "created_at", "updated_at", "tenant_id")
_CHUNK_COLUMNS = ("id", "library_id", "source_url", "document_title", "section_header",
                  "chunk_index", "content_hash", "has_code", "char_count", "content",
                  "metadata_json", "document_id", "version_id", "source_sha256", "active",
                  "tombstoned", "created_at")


def copy_legacy_knowledge(conn: sqlite3.Connection, source_path: str) -> bool:
    """Copy the Knowledge tables of *source_path* into the store behind
    *conn* (its own schema, already created). One transaction; True when it
    committed. The caller rebuilds the keyword index from the copied chunks
    (``rebuild_fts``): the source's index is never copied.

    Only columns both sides have are copied, by name; a seed that is not an
    http(s) URL is dropped (KB-S09). The source is only read. Used for the
    first open after the move out of ``settings.db`` and for a migration
    bundle in the older layout.
    """
    try:
        conn.execute("ATTACH DATABASE ? AS legacy_kb", (str(source_path),))
    except sqlite3.Error:
        logger.warning("[KnowledgeStore] could not open %s to move the Knowledge tables",
                       source_path, exc_info=True)
        return False
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM legacy_kb.sqlite_master WHERE type = 'table'")}
        if "knowledge_libraries" not in tables:
            return True

        def columns(table: str, wanted: tuple[str, ...]) -> list[str]:
            have = {r[1] for r in conn.execute(f"PRAGMA legacy_kb.table_info({table})")}
            return [c for c in wanted if c in have]

        libs = columns("knowledge_libraries", _LIBRARY_COLUMNS)
        if not {"id", "name", "created_at", "updated_at"} <= set(libs):
            logger.warning("[KnowledgeStore] %s holds a Knowledge layout this version cannot "
                           "read; nothing was moved", source_path)
            return False
        chunk_cols = columns("knowledge_chunks", _CHUNK_COLUMNS) if "knowledge_chunks" in tables else []
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                f"INSERT OR IGNORE INTO knowledge_libraries ({', '.join(libs)}) "
                f"SELECT {', '.join(libs)} FROM legacy_kb.knowledge_libraries"
            )
            if "seed_url" in libs:
                bad = [r[0] for r in conn.execute(
                    "SELECT id, seed_url FROM knowledge_libraries WHERE seed_url != ''").fetchall()
                    if not _is_web_url(r[1])]
                conn.executemany("UPDATE knowledge_libraries SET seed_url = '' WHERE id = ?",
                                 [(b,) for b in bad])
            if {"id", "library_id", "source_url", "chunk_index", "content_hash", "content",
                    "created_at"} <= set(chunk_cols):
                conn.execute(
                    f"INSERT OR IGNORE INTO knowledge_chunks ({', '.join(chunk_cols)}) "
                    f"SELECT {', '.join(chunk_cols)} FROM legacy_kb.knowledge_chunks"
                )
            moved_libs = conn.execute("SELECT COUNT(*) FROM legacy_kb.knowledge_libraries").fetchone()[0]
            held_libs = conn.execute("SELECT COUNT(*) FROM knowledge_libraries").fetchone()[0]
            if held_libs < moved_libs:
                raise sqlite3.IntegrityError("not every library was copied")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except sqlite3.Error:
        logger.warning("[KnowledgeStore] moving the Knowledge tables from %s failed; both files "
                       "are unchanged and the move is tried again at the next open",
                       source_path, exc_info=True)
        return False
    finally:
        try:
            conn.execute("DETACH DATABASE legacy_kb")
        except sqlite3.Error:
            pass
    logger.info("[KnowledgeStore] moved the Knowledge Library from %s", Path(source_path).name)
    return True


def _is_web_url(value: str) -> bool:
    try:
        validate_web_url(value)
        return True
    except KnowledgeUrlRefused:
        return False


def _drop_legacy_tables(settings_path: str) -> bool:
    """Drop the moved Knowledge tables from ``settings.db``: a copy kept
    there would hold a deleted library's text for good. True when dropped."""
    try:
        legacy = sqlite3.connect(settings_path, timeout=5, isolation_level=None)
    except sqlite3.Error:
        return False
    try:
        legacy.execute("BEGIN IMMEDIATE")
        for table in ("knowledge_chunks_fts", "knowledge_chunks", "knowledge_libraries"):
            legacy.execute(f"DROP TABLE IF EXISTS {table}")
        legacy.execute("COMMIT")
        logger.info("[KnowledgeStore] removed the moved Knowledge tables from settings.db")
        return True
    except sqlite3.Error:
        if legacy.in_transaction:
            legacy.execute("ROLLBACK")
        logger.warning("[KnowledgeStore] could not remove the moved Knowledge tables from "
                       "settings.db; tried again at the next open", exc_info=True)
        return False
    finally:
        legacy.close()


def _compact_settings_db(settings_path: str) -> bool:
    """VACUUM ``settings.db`` once its Knowledge tables are gone (2026-11,
    FA-142): a dropped table's pages stay in the file, free but holding the
    libraries' text, until the file is rebuilt (29 MB on the live install).
    True when done; a busy file is tried again at the next open."""
    try:
        conn = sqlite3.connect(settings_path, timeout=5, isolation_level=None)
    except sqlite3.Error:
        return False
    try:
        before = Path(settings_path).stat().st_size
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        logger.info("[KnowledgeStore] compacted settings.db after the Knowledge move: %d -> %d bytes",
                    before, Path(settings_path).stat().st_size)
        return True
    except (sqlite3.Error, OSError):
        logger.info("[KnowledgeStore] settings.db could not be compacted now; tried again at the "
                    "next open", exc_info=True)
        return False
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════
# Process-wide singleton
# ══════════════════════════════════════════════════════════════════════════

_knowledge_store: KnowledgeStore | None = None
_knowledge_store_init_lock = threading.Lock()


def get_knowledge_store() -> KnowledgeStore:
    """Return the shared :class:`KnowledgeStore` singleton.

    Lazily creates a default instance on first call.  All components must
    use this instead of constructing ``KnowledgeStore()`` directly, so they
    share one SQLite connection and one ``threading.Lock``. Creation is
    double-checked-locked (audit L-16): two threads racing the first call
    used to each build a store, and the loser's connection/lock diverged.
    """
    global _knowledge_store
    if _knowledge_store is None:
        with _knowledge_store_init_lock:
            if _knowledge_store is None:
                _knowledge_store = KnowledgeStore()
    return _knowledge_store


def reset_knowledge_store() -> None:
    """Drop the singleton reference (used by test teardown)."""
    global _knowledge_store
    if _knowledge_store is not None:
        _knowledge_store.close()
    _knowledge_store = None
