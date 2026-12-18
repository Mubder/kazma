"""Tenant-isolated SQLite metadata repository for document intelligence."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.db.sqlite_columns import add_missing_columns

from .models import (
    ArtifactId,
    BlobId,
    DocumentId,
    JsonValue,
    VersionId,
    new_artifact_id,
    new_blob_id,
    new_document_id,
    new_version_id,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ArtifactRecord",
    "BlobRecord",
    "DocumentAccessError",
    "DocumentRecord",
    "DocumentChunkRecord",
    "DocumentNotHeld",
    "DocumentRepository",
    "IndexRecord",
    "PublicationNotHeld",
    "StillSearchable",
    "TombstoneRecord",
    "VersionRecord",
    "gc_marks_from_rows",
]

#: How long a statement waits for another connection's write lock.
_BUSY_TIMEOUT_MS = 5000
#: How long a document's hold waits for another process's
#: (:meth:`DocumentRepository.holding_document_index`): a publication holds
#: it while it writes the library's rows, longer than one statement.
_HOLD_WAIT_MS = 30_000

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_BLOB_KINDS = frozenset({"quarantine", "originals", "artifacts"})
_ACL_PERMISSIONS = frozenset({"read", "write", "owner"})
#: The ACL grants that satisfy each permission (the document's owner always
#: does). One table for the per-document check and the joined listing.
_ACL_COVERS: dict[str, frozenset[str]] = {
    "read": frozenset({"read", "write", "owner"}),
    "write": frozenset({"write", "owner"}),
    "owner": frozenset({"owner"}),
}


def gc_marks_from_rows(
    sources: Iterable[tuple[str, str]],
    artifacts: Iterable[tuple[str, str]],
    versions: Iterable[tuple[str, str, str]],
    blob_ids: set[Any],
) -> dict[str, Any]:
    """The garbage collector's live reference sets, from ``(tenant, sha)``,
    ``(tenant, sha)`` and ``(tenant, document, version)`` rows: each set for
    the install and per tenant (``*_by_tenant``). A space's files are in its
    own folder (Spaces S1-12), so a folder keeps only its tenants' references.

    The install-wide sets hold every row, a row with no tenant name too (a
    restored or hand-edited catalog): the root keeps them all, and such a
    row has no folder of its own, so it is in no ``*_by_tenant`` set.
    """
    keep_source: set[str] = set()
    keep_artifacts: set[str] = set()
    keep_versions: set[tuple[str, str]] = set()
    by_source: dict[str, set[str]] = {}
    by_artifact: dict[str, set[str]] = {}
    by_version: dict[str, set[tuple[str, str]]] = {}
    for tenant, sha in sources:
        if sha:
            keep_source.add(str(sha))
            if tenant:
                by_source.setdefault(str(tenant), set()).add(str(sha))
    for tenant, sha in artifacts:
        if sha:
            keep_artifacts.add(str(sha))
            if tenant:
                by_artifact.setdefault(str(tenant), set()).add(str(sha))
    for tenant, document_id, version_id in versions:
        if document_id and version_id:
            keep_versions.add((str(document_id), str(version_id)))
            if tenant:
                by_version.setdefault(str(tenant), set()).add((str(document_id), str(version_id)))
    return {
        "keep_source": keep_source,
        "keep_artifacts": keep_artifacts,
        "keep_versions": keep_versions,
        "keep_source_by_tenant": by_source,
        "keep_artifacts_by_tenant": by_artifact,
        "keep_versions_by_tenant": by_version,
        "referenced_blob_ids": blob_ids,
    }

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    title TEXT NOT NULL,
    current_version_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_blobs (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    storage_kind TEXT NOT NULL CHECK (storage_kind IN ('quarantine', 'originals', 'artifacts')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, sha256, storage_kind)
);

CREATE TABLE IF NOT EXISTS document_versions (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    source_blob_id TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, document_id, version_number),
    UNIQUE (tenant_id, document_id, source_sha256),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id),
    FOREIGN KEY (source_blob_id, tenant_id) REFERENCES document_blobs(id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_artifacts (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    blob_id TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, version_id, artifact_type, blob_id),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id),
    FOREIGN KEY (version_id, tenant_id) REFERENCES document_versions(id, tenant_id),
    FOREIGN KEY (blob_id, tenant_id) REFERENCES document_blobs(id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_acl (
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    permission TEXT NOT NULL CHECK (permission IN ('read', 'write', 'owner')),
    granted_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, document_id, principal_id),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_tombstones (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    deleted_by TEXT NOT NULL,
    reason TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, document_id),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_chunks (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    library_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    chunk_hash TEXT NOT NULL,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    block_ids_json TEXT NOT NULL,
    block_hashes_json TEXT NOT NULL,
    coordinates_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    index_status TEXT NOT NULL CHECK (
        index_status IN ('indexed', 'failed', 'tombstoned')
    ),
    active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, library_id, id),
    UNIQUE (tenant_id, library_id, version_id, chunk_index),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id),
    FOREIGN KEY (version_id, tenant_id) REFERENCES document_versions(id, tenant_id)
);

CREATE INDEX IF NOT EXISTS idx_documents_tenant_updated
    ON documents(tenant_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_versions_tenant_document
    ON document_versions(tenant_id, document_id, version_number);
CREATE INDEX IF NOT EXISTS idx_blobs_tenant_sha
    ON document_blobs(tenant_id, sha256);
CREATE INDEX IF NOT EXISTS idx_artifacts_tenant_version
    ON document_artifacts(tenant_id, version_id);
CREATE INDEX IF NOT EXISTS idx_acl_tenant_principal
    ON document_acl(tenant_id, principal_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_scope
    ON document_chunks(tenant_id, library_id, document_id, active);
"""


class DocumentAccessError(PermissionError):
    """Raised when a tenant or principal cannot access a document resource."""


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: DocumentId
    tenant_id: str
    owner_id: str
    title: str
    current_version_id: VersionId | None
    metadata: dict[str, JsonValue]
    created_at: str
    updated_at: str
    deleted_at: str | None


@dataclass(frozen=True, slots=True)
class BlobRecord:
    id: BlobId
    tenant_id: str
    sha256: str
    byte_size: int
    storage_kind: str
    created_at: str


@dataclass(frozen=True, slots=True)
class VersionRecord:
    id: VersionId
    tenant_id: str
    document_id: DocumentId
    version_number: int
    source_blob_id: BlobId
    source_sha256: str
    original_filename: str
    mime_type: str
    metadata: dict[str, JsonValue]
    created_at: str


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    id: ArtifactId
    tenant_id: str
    document_id: DocumentId
    version_id: VersionId
    blob_id: BlobId
    artifact_type: str
    metadata: dict[str, JsonValue]
    created_at: str


#: Asked by an unindex's record of what it took out
#: (:meth:`DocumentRepository.tombstone_document_chunks`): which of these
#: chunk ids the library holds searchable now -- rows that keep their record.
StillSearchable = Callable[[list[str]], Collection[str]]


class IndexRecord(NamedTuple):
    """What the Documents store records as searchable for one document in
    one library (``while_index_record_held``): the versions, the chunk ids
    (the store's own, ``knowledge_chunk_id`` makes the library's), the
    publications those rows record (``''``: a row recorded before
    publications were named) and their places in the document's order
    (:data:`SEQUENCE_COLUMN`; 0: recorded before there was one). One version
    at most: a record replaces every row of the document in the library."""

    versions: frozenset[str]
    chunk_ids: frozenset[str]
    publications: frozenset[str]
    sequences: frozenset[int] = frozenset()

    @classmethod
    def of_rows(cls, rows: Iterable[tuple[Any, ...]]) -> IndexRecord:
        """From ``(version_id, chunk_id, publication[, index_sequence])`` rows."""
        listed = [(str(row[0]), str(row[1]), str(row[2] or ""), int(row[3] or 0) if len(row) > 3 else 0)
                  for row in rows]
        return cls(frozenset(v for v, _c, _p, _s in listed), frozenset(c for _v, c, _p, _s in listed),
                   frozenset(p for _v, _c, p, _s in listed), frozenset(s for _v, _c, _p, s in listed))

    @property
    def sequence(self) -> int:
        """The recorded publication's place in the document's order (0: unknown)."""
        return max(self.sequences, default=0) if len(self.sequences) == 1 else 0


#: The column a record names its publication by: the token Knowledge wrote
#: the chunks under (``KnowledgeStore.publish_document_version``). An unindex
#: is finished, and an undo decides, by it (the eighth re-check: a version id
#: alone could not tell a removal from a later publication of that version).
PUBLICATION_COLUMN = ("publication", "TEXT NOT NULL DEFAULT ''")

#: The place of an event in its document's order, the same number in both
#: stores (the ninth re-check: a publication's random token names it but
#: does not say what came first). On ``documents`` the document's counter:
#: the last number given out (:meth:`DocumentRepository.next_index_sequence`,
#: always past every number either store holds for the document). On
#: ``document_chunks`` the publication a record names, or the withdrawal
#: that marked the row. 0: written before there was an order.
SEQUENCE_COLUMN = ("index_sequence", "INTEGER NOT NULL DEFAULT 0")


class PublicationNotHeld(RuntimeError):
    """A publication's record refused: the library no longer holds every
    chunk it would record (:meth:`DocumentRepository.record_indexed_version`
    with ``still_published``) -- a delete or an unindex took them out after
    they were written. Nothing was recorded."""


class DocumentNotHeld(RuntimeError):
    """A write that decides by what a Knowledge library holds -- a
    publication's record, an unindex's mark, the document's order -- asked
    for outside the document's hold (``holding_document_index``): refused
    before anything is written. Such a decision is made by one owner across
    processes or not at all (the ninth re-check)."""


def require_still_published(still_published: StillSearchable, chunks: list[Any]) -> None:
    """Inside a record's write transaction: raise :class:`PublicationNotHeld`
    unless *still_published* says the library holds every chunk of *chunks*
    now. Both metadata backends ask it, serialized with an unindex's mark of
    the same document (``tombstone_document_chunks(still_searchable=...)``):
    whichever writes first, a record is never left for chunks a delete or
    an unindex took out (the sixth re-check, Part 1)."""
    wanted = [str(item.chunk_id) for item in chunks]
    held = set(still_published(wanted))
    missing = sum(1 for chunk in wanted if chunk not in held)
    if missing:
        raise PublicationNotHeld(
            f"the library no longer holds {missing} of the {len(wanted)} chunks this record is for")


def _chunk_ids_by_entry(rows: Iterable[tuple[Any, ...]]) -> dict[tuple[str, str, str, str], frozenset[str]]:
    """``(tenant, library, document, version, chunk_id)`` rows, by entry."""
    found: dict[tuple[str, str, str, str], set[str]] = {}
    for tenant, library, document, version, chunk in rows:
        found.setdefault((str(tenant), str(library), str(document), str(version)), set()).add(str(chunk))
    return {entry: frozenset(chunks) for entry, chunks in found.items()}


@dataclass(frozen=True, slots=True)
class TombstoneRecord:
    id: str
    tenant_id: str
    document_id: DocumentId
    deleted_by: str
    reason: str
    deleted_at: str


@dataclass(frozen=True, slots=True)
class DocumentChunkRecord:
    id: str
    tenant_id: str
    library_id: str
    document_id: DocumentId
    version_id: VersionId
    source_url: str
    source_sha256: str
    chunk_index: int
    chunk_hash: str
    page_start: int
    page_end: int
    block_ids: tuple[str, ...]
    block_hashes: tuple[str, ...]
    coordinates: tuple[dict[str, Any], ...]
    provenance: dict[str, Any]
    metadata: dict[str, Any]
    index_status: str
    active: bool
    created_at: str
    updated_at: str
    #: The Knowledge publication the row records (:data:`PUBLICATION_COLUMN`).
    publication: str = ""
    #: Its place in the document's order (:data:`SEQUENCE_COLUMN`).
    index_sequence: int = 0


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _required(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must not be empty")
    return normalized


def _sha256(value: str) -> str:
    normalized = str(value).strip()
    if not _SHA256_RE.fullmatch(normalized):
        raise ValueError("sha256 must contain exactly 64 lowercase hexadecimal characters")
    return normalized


def _json_object(value: Mapping[str, Any] | None) -> str:
    candidate = dict(value or {})
    try:
        return json.dumps(
            candidate,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("metadata must be a JSON-serializable object") from exc


def _decode_json(value: str) -> dict[str, JsonValue]:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("stored metadata is not an object")
    return decoded


def _document(row: sqlite3.Row) -> DocumentRecord:
    return DocumentRecord(
        id=DocumentId(row["id"]),
        tenant_id=row["tenant_id"],
        owner_id=row["owner_id"],
        title=row["title"],
        current_version_id=(
            VersionId(row["current_version_id"]) if row["current_version_id"] else None
        ),
        metadata=_decode_json(row["metadata_json"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


def _blob(row: sqlite3.Row) -> BlobRecord:
    return BlobRecord(
        id=BlobId(row["id"]),
        tenant_id=row["tenant_id"],
        sha256=row["sha256"],
        byte_size=int(row["byte_size"]),
        storage_kind=row["storage_kind"],
        created_at=row["created_at"],
    )


def _version(row: sqlite3.Row) -> VersionRecord:
    return VersionRecord(
        id=VersionId(row["id"]),
        tenant_id=row["tenant_id"],
        document_id=DocumentId(row["document_id"]),
        version_number=int(row["version_number"]),
        source_blob_id=BlobId(row["source_blob_id"]),
        source_sha256=row["source_sha256"],
        original_filename=row["original_filename"],
        mime_type=row["mime_type"],
        metadata=_decode_json(row["metadata_json"]),
        created_at=row["created_at"],
    )


def _artifact(row: sqlite3.Row) -> ArtifactRecord:
    return ArtifactRecord(
        id=ArtifactId(row["id"]),
        tenant_id=row["tenant_id"],
        document_id=DocumentId(row["document_id"]),
        version_id=VersionId(row["version_id"]),
        blob_id=BlobId(row["blob_id"]),
        artifact_type=row["artifact_type"],
        metadata=_decode_json(row["metadata_json"]),
        created_at=row["created_at"],
    )


def _chunk(row: sqlite3.Row) -> DocumentChunkRecord:
    return DocumentChunkRecord(
        id=row["id"],
        tenant_id=row["tenant_id"],
        library_id=row["library_id"],
        document_id=DocumentId(row["document_id"]),
        version_id=VersionId(row["version_id"]),
        source_url=row["source_url"],
        source_sha256=row["source_sha256"],
        chunk_index=int(row["chunk_index"]),
        chunk_hash=row["chunk_hash"],
        page_start=int(row["page_start"]),
        page_end=int(row["page_end"]),
        block_ids=tuple(json.loads(row["block_ids_json"])),
        block_hashes=tuple(json.loads(row["block_hashes_json"])),
        coordinates=tuple(json.loads(row["coordinates_json"])),
        provenance=dict(json.loads(row["provenance_json"])),
        metadata=dict(json.loads(row["metadata_json"])),
        index_status=row["index_status"],
        active=bool(row["active"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        publication=str(row["publication"] or "") if "publication" in row.keys() else "",
        index_sequence=int(row["index_sequence"] or 0) if "index_sequence" in row.keys() else 0,
    )


class IndexTransaction:
    """Work deferred until the outer Documents transaction actually ends.

    SQLite holds share one repository connection. Postgres repositories
    sharing a pool join the same thread's open transaction on that pool.
    """

    _threads = threading.local()

    def __init__(self) -> None:
        self.success: list[Callable[[], None]] = []
        self.rollback: list[Callable[[], None]] = []
        self.cleanup: list[Callable[[], None]] = []

    @classmethod
    def current(cls, owner: Any) -> IndexTransaction | None:
        return getattr(cls._threads, "active", {}).get(id(owner))

    @classmethod
    @contextmanager
    def tracking(cls, owner: Any) -> Iterator[None]:
        if cls.current(owner) is not None:
            yield
            return
        active = vars(cls._threads).setdefault("active", {})
        transaction = active[id(owner)] = cls()
        committed = False
        try:
            yield
            committed = True
        finally:
            # Undo takes a new hold and reads the surviving record.
            del active[id(owner)]
            try:
                if not committed:
                    for undo in reversed(transaction.rollback):
                        undo()
            finally:
                for cleanup in transaction.cleanup:
                    cleanup()
            if committed:
                for work in transaction.success:
                    work()


class DocumentRepository:
    """Durable Phase 2 metadata store with mandatory tenant constraints."""

    backend_name = "sqlite"
    multi_replica = False

    def __init__(
        self,
        db_path: str | Path,
        *,
        tenant_quota_bytes: int | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        if tenant_quota_bytes is None:
            from .config import get_document_config

            tenant_quota_bytes = get_document_config().quota_tenant_bytes
        if isinstance(tenant_quota_bytes, bool) or int(tenant_quota_bytes) <= 0:
            raise ValueError("tenant_quota_bytes must be a positive integer")
        self._tenant_quota_bytes = int(tenant_quota_bytes)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        #: How deep this thread is in a document's index hold
        #: (:meth:`holding_document_index`): its writes are savepoints then.
        self._holds = threading.local()
        self._open_connection()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            add_missing_columns(self._conn, "document_chunks", (PUBLICATION_COLUMN, SEQUENCE_COLUMN))
            add_missing_columns(self._conn, "documents", (SEQUENCE_COLUMN,))

    def _open_connection(self) -> None:
        """Open the repository's connection: autocommit, every pragma."""
        self._conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        apply_sqlite_pragmas(self._conn, busy_timeout=_BUSY_TIMEOUT_MS)
        self._conn.execute("PRAGMA foreign_keys=ON")

    def _rollback_or_reopen(self) -> None:
        """End a transaction this repository opened and did not commit, with
        the lock held: ``ROLLBACK``. When that cannot be confirmed -- the
        rollback raised, or the connection still holds a transaction -- the
        connection is closed (which ends it) and another opened in its place:
        one left open would keep the write lock and its snapshot for every
        later call (the seventh re-check, Part 1). Never raises: the failure
        that got here is the one the caller says."""
        conn = self._conn
        try:
            if not conn.in_transaction:
                return
            conn.execute("ROLLBACK")
            if not conn.in_transaction:
                return
        except sqlite3.Error:
            logger.warning("[documents.repository] a transaction could not be rolled back; its connection "
                           "is closed and another opened", exc_info=True)
        try:
            conn.close()  # closing ends the transaction: SQLite rolls it back
        except sqlite3.Error:
            logger.warning("[documents.repository] a connection whose transaction could not be rolled back "
                           "did not close cleanly", exc_info=True)
        try:
            self._open_connection()
        except sqlite3.Error:
            logger.warning("[documents.repository] the connection could not be opened again; the next call "
                           "says so", exc_info=True)

    def close(self) -> None:
        """Close this repository's connection."""
        with self._lock:
            self._conn.close()

    # ── a document's index hold: one owner across processes ─────────────

    @property
    def index_transaction(self) -> IndexTransaction | None:
        return IndexTransaction.current(self)

    def _held(self) -> bool:
        return getattr(self._holds, "depth", 0) > 0

    @contextmanager
    def holding_document_index(self, *, tenant_id: str, document_id: DocumentId) -> Iterator[None]:
        """Hold the document's index -- what the two stores say about it --
        for the block, across processes: every decision that changes either
        store about the document (a publication and its record, an undo, an
        unindex and its mark, every repair of the index reconcile) is made
        and acted on inside it, from reads taken inside it (the ninth
        re-check: a lock of one process let another process's repair act on
        reads taken before a removal).

        SQLite: a ``BEGIN IMMEDIATE`` transaction on this store -- its write
        lock, which every other process's hold, record and mark waits for --
        committed when the block ends (rolled back when it raises). The
        store's own writes inside run as savepoints of it
        (:meth:`_write_transaction`); a hold already open on this thread is
        joined (one write lock covers every document). Knowledge is written
        inside the hold and commits on its own: a hold is taken before any
        Knowledge write transaction, never while one is open. Another
        process's hold is waited for up to :data:`_HOLD_WAIT_MS`."""
        _required(tenant_id, "tenant_id")
        DocumentId(document_id)
        with IndexTransaction.tracking(self), self._lock:
            if self._held():
                self._holds.depth += 1
                try:
                    yield
                finally:
                    self._holds.depth -= 1
                return
            self._busy_timeout(_HOLD_WAIT_MS)
            try:
                self._conn.execute("BEGIN IMMEDIATE")
            finally:
                self._busy_timeout(_BUSY_TIMEOUT_MS)
            try:
                self._holds.depth = 1
                try:
                    yield
                finally:
                    self._holds.depth = 0
                self._conn.execute("COMMIT")
            finally:
                self._rollback_or_reopen()  # anything raised, the COMMIT too: nothing of the hold is kept

    def _busy_timeout(self, milliseconds: int) -> None:
        """How long the next statements wait for another connection's write
        lock. Best effort: a setting that could not be changed leaves the
        last one (the wait, not what is written, is all it changes)."""
        try:
            self._conn.execute(f"PRAGMA busy_timeout = {int(milliseconds)}")
        except sqlite3.Error:
            logger.warning("[documents.repository] the wait for another process's write lock could not be set "
                           "to %d ms", milliseconds, exc_info=True)

    @contextmanager
    def _write_transaction(self) -> Iterator[None]:
        """One write of this store, whole or not at all: its own ``BEGIN
        IMMEDIATE`` transaction, or -- inside this thread's document hold --
        a savepoint of the hold's (the hold commits it, or rolls it back)."""
        with self._lock:
            if self._held():
                self._conn.execute("SAVEPOINT kazma_document_write")
                whole = False
                try:
                    yield
                    whole = True
                finally:
                    if not whole:  # anything raised: nothing of this write stays in the hold
                        self._conn.execute("ROLLBACK TO kazma_document_write")
                    self._conn.execute("RELEASE kazma_document_write")
                return
            self._conn.execute("BEGIN IMMEDIATE")  # one that fails began nothing of this method's to end
            try:
                yield
                self._conn.execute("COMMIT")
            finally:
                # Anything raised -- a statement, a reader's answer, the
                # COMMIT itself -- writes nothing, and leaves no transaction
                # open on the connection.
                self._rollback_or_reopen()

    def next_index_sequence(self, *, tenant_id: str, document_id: DocumentId, floor: int = 0) -> int:
        """The next place in the document's order (:data:`SEQUENCE_COLUMN`):
        past the document's counter, every number its rows here hold and
        *floor* -- the highest the Knowledge store holds for it -- so a
        store restored from an older copy never hands out a number either
        store already holds. Only inside the document's hold
        (:meth:`holding_document_index`): the counter moves with what the
        hold writes, and two holders never get the same number."""
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        with self._lock:
            if not self._held():
                raise DocumentNotHeld("a document's index order moves only inside its hold")
            counter = self._conn.execute(
                "SELECT index_sequence FROM documents WHERE tenant_id = ? AND id = ?",
                (tenant, str(document)),
            ).fetchone()
            rows = self._conn.execute(
                "SELECT COALESCE(MAX(index_sequence), 0) FROM document_chunks WHERE tenant_id = ? AND document_id = ?",
                (tenant, str(document)),
            ).fetchone()
            following = max(int(counter[0] or 0) if counter is not None else 0, int(rows[0] or 0), int(floor)) + 1
            self._conn.execute(
                "UPDATE documents SET index_sequence = ? WHERE tenant_id = ? AND id = ?",
                (following, tenant, str(document)),
            )
        return following

    def create_document(
        self,
        *,
        tenant_id: str,
        owner_id: str,
        title: str,
        metadata: Mapping[str, Any] | None = None,
        document_id: DocumentId | None = None,
    ) -> DocumentRecord:
        tenant = _required(tenant_id, "tenant_id")
        owner = _required(owner_id, "owner_id")
        normalized_title = _required(title, "title")
        identifier = DocumentId(document_id) if document_id else new_document_id()
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO documents
                    (id, tenant_id, owner_id, title, metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(identifier),
                    tenant,
                    owner,
                    normalized_title,
                    _json_object(metadata),
                    now,
                    now,
                ),
            )
            row = self._conn.execute(
                "SELECT * FROM documents WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
        if row is None:
            raise RuntimeError("document insert succeeded but record was not found")
        return _document(row)

    def get_document(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str | None = None,
        include_deleted: bool = False,
    ) -> DocumentRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        with self._lock:
            suffix = "" if include_deleted else " AND deleted_at IS NULL"
            row = self._conn.execute(
                f"SELECT * FROM documents WHERE tenant_id = ? AND id = ?{suffix}",
                (tenant, str(identifier)),
            ).fetchone()
            if row is not None and actor_id is not None:
                self._require_access_locked(tenant, identifier, actor_id, "read")
        return _document(row) if row is not None else None

    def list_documents(
        self,
        *,
        tenant_id: str,
        owner_id: str | None = None,
        include_deleted: bool = False,
    ) -> list[DocumentRecord]:
        tenant = _required(tenant_id, "tenant_id")
        clauses = ["tenant_id = ?"]
        params: list[str] = [tenant]
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(_required(owner_id, "owner_id"))
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM documents WHERE {' AND '.join(clauses)} ORDER BY created_at, id",
                params,
            ).fetchall()
        return [_document(row) for row in rows]

    def list_documents_by_access(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        permission: str = "read",
        granted: bool = True,
    ) -> list[DocumentRecord]:
        """The tenant's live documents *actor_id* holds *permission* on (or,
        with ``granted=False``, does not), in one joined query.

        The listing asked :meth:`has_access` once per document (audit
        2026-10-26 AUD-115): a page of documents was a query per document,
        and the operator grant re-checked every document every minute. Same
        rule as :meth:`has_access` (owner, or an ACL row that covers it).
        """
        tenant = _required(tenant_id, "tenant_id")
        actor = _required(actor_id, "actor_id")
        if permission not in _ACL_PERMISSIONS:
            raise ValueError(f"invalid permission: {permission!r}")
        allowed = sorted(_ACL_COVERS[permission])
        marks = ", ".join("?" for _ in allowed)
        held = f"(d.owner_id = ? OR COALESCE(a.permission, '') IN ({marks}))"
        condition = held if granted else "NOT " + held
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT d.* FROM documents d
                LEFT JOIN document_acl a
                  ON a.tenant_id = d.tenant_id
                 AND a.document_id = d.id
                 AND a.principal_id = ?
                WHERE d.tenant_id = ? AND d.deleted_at IS NULL
                  AND {condition}
                ORDER BY d.created_at, d.id
                """,
                (actor, tenant, actor, *allowed),
            ).fetchall()
        return [_document(row) for row in rows]

    def assert_owner(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
    ) -> None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1 FROM documents
                WHERE tenant_id = ? AND id = ? AND owner_id = ? AND deleted_at IS NULL
                """,
                (tenant, str(identifier), actor),
            ).fetchone()
        if row is None:
            raise DocumentAccessError("document is unavailable or actor is not its owner")

    def has_access(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
        permission: str = "read",
    ) -> bool:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        if permission not in _ACL_PERMISSIONS:
            raise ValueError(f"invalid permission: {permission!r}")
        with self._lock:
            try:
                self._require_access_locked(tenant, identifier, actor, permission)
            except DocumentAccessError:
                return False
        return True

    def grant_access(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
        principal_id: str,
        permission: str,
    ) -> None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        principal = _required(principal_id, "principal_id")
        if permission not in _ACL_PERMISSIONS:
            raise ValueError(f"invalid permission: {permission!r}")
        with self._lock:
            self._require_owner_locked(tenant, identifier, actor)
            self._conn.execute(
                """
                INSERT INTO document_acl
                    (tenant_id, document_id, principal_id, permission, granted_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, document_id, principal_id)
                DO UPDATE SET permission = excluded.permission,
                              granted_by = excluded.granted_by,
                              created_at = excluded.created_at
                """,
                (tenant, str(identifier), principal, permission, actor, _now()),
            )

    def taken_out(self, *, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The tenant's documents taken out by their makers (Spaces S2-12):
        tombstones Kazma's move wrote (reason ``taken_out``) with the title
        the document had, newest first."""
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.document_id, d.title, t.deleted_by, t.deleted_at
                FROM document_tombstones t
                JOIN documents d ON d.tenant_id = t.tenant_id AND d.id = t.document_id
                WHERE t.tenant_id = ? AND t.reason = 'taken_out'
                ORDER BY t.deleted_at DESC, t.id
                LIMIT ?
                """,
                (tenant, int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_member_access(self, *, tenant_id: str, principal_id: str) -> list[str]:
        """Take back *principal_id*'s ACL rows on the tenant's documents it
        does not own (Spaces S2-12: a member who leaves a shared space, or is
        removed). Its own documents stay its own. One statement; returns the
        documents whose row went."""
        tenant = _required(tenant_id, "tenant_id")
        principal = _required(principal_id, "principal_id")
        with self._lock:
            rows = self._conn.execute(
                """
                DELETE FROM document_acl
                WHERE tenant_id = ? AND principal_id = ?
                  AND document_id IN (
                      SELECT id FROM documents WHERE tenant_id = ? AND owner_id != ?
                  )
                RETURNING document_id
                """,
                (tenant, principal, tenant, principal),
            ).fetchall()
        return [str(row["document_id"]) for row in rows]

    def register_blob(
        self,
        *,
        tenant_id: str,
        sha256: str,
        byte_size: int,
        storage_kind: str,
        blob_id: BlobId | None = None,
    ) -> BlobRecord:
        tenant = _required(tenant_id, "tenant_id")
        digest = _sha256(sha256)
        if isinstance(byte_size, bool) or int(byte_size) < 0:
            raise ValueError("byte_size must be a non-negative integer")
        size = int(byte_size)
        if storage_kind not in _BLOB_KINDS:
            raise ValueError(f"invalid storage kind: {storage_kind!r}")
        identifier = BlobId(blob_id) if blob_id else new_blob_id()
        with self._lock:
            existing = self._conn.execute(
                """
                SELECT * FROM document_blobs
                WHERE tenant_id = ? AND sha256 = ? AND storage_kind = ?
                """,
                (tenant, digest, storage_kind),
            ).fetchone()
            if existing is not None:
                if int(existing["byte_size"]) != size:
                    raise ValueError("existing blob metadata has a conflicting byte size")
                return _blob(existing)
            try:
                self._conn.execute(
                    """
                    INSERT INTO document_blobs
                        (id, tenant_id, sha256, byte_size, storage_kind, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (str(identifier), tenant, digest, size, storage_kind, _now()),
                )
            except sqlite3.IntegrityError:
                # Lost a concurrent insert race on the UNIQUE natural key —
                # fall through to the re-fetch by natural key below.
                pass
            row = self._conn.execute(
                "SELECT * FROM document_blobs WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
            # Re-fetch by natural key so a lost cross-process INSERT race
            # (UNIQUE tenant_id+sha256+storage_kind raised IntegrityError,
            # caught below) still returns the winner's canonical row instead
            # of the locally-minted id that never landed (audit finding).
            if row is None:
                row = self._conn.execute(
                    "SELECT * FROM document_blobs WHERE tenant_id = ? AND sha256 = ? AND storage_kind = ?",
                    (tenant, digest, storage_kind),
                ).fetchone()
        if row is None:
            raise RuntimeError("blob insert succeeded but record was not found")
        return _blob(row)

    def get_blob(self, *, tenant_id: str, blob_id: BlobId) -> BlobRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = BlobId(blob_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM document_blobs WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
        return _blob(row) if row is not None else None

    def create_version(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
        source_blob_id: BlobId,
        source_sha256: str,
        original_filename: str,
        mime_type: str,
        metadata: Mapping[str, Any] | None = None,
        version_id: VersionId | None = None,
    ) -> VersionRecord:
        tenant = _required(tenant_id, "tenant_id")
        doc_id = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        blob_id = BlobId(source_blob_id)
        digest = _sha256(source_sha256)
        filename = _required(original_filename, "original_filename")
        mime = _required(mime_type, "mime_type")
        identifier = VersionId(version_id) if version_id else new_version_id()
        with self._lock:
            self._require_access_locked(tenant, doc_id, actor, "write")
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                blob_row = self._conn.execute(
                    "SELECT * FROM document_blobs WHERE tenant_id = ? AND id = ?",
                    (tenant, str(blob_id)),
                ).fetchone()
                if blob_row is None or blob_row["sha256"] != digest:
                    raise ValueError("source blob is unavailable or its checksum does not match")
                existing = self._conn.execute(
                    """
                    SELECT * FROM document_versions
                    WHERE tenant_id = ? AND document_id = ? AND source_sha256 = ?
                    """,
                    (tenant, str(doc_id), digest),
                ).fetchone()
                if existing is not None:
                    self._conn.execute("COMMIT")
                    return _version(existing)
                self._require_blob_quota_locked(tenant, blob_id)
                next_row = self._conn.execute(
                    """
                    SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version
                    FROM document_versions
                    WHERE tenant_id = ? AND document_id = ?
                    """,
                    (tenant, str(doc_id)),
                ).fetchone()
                number = int(next_row["next_version"])
                now = _now()
                self._conn.execute(
                    """
                    INSERT INTO document_versions
                        (id, tenant_id, document_id, version_number, source_blob_id,
                         source_sha256, original_filename, mime_type, metadata_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(identifier),
                        tenant,
                        str(doc_id),
                        number,
                        str(blob_id),
                        digest,
                        filename,
                        mime,
                        _json_object(metadata),
                        now,
                    ),
                )
                self._conn.execute(
                    """
                    UPDATE documents SET current_version_id = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (str(identifier), now, tenant, str(doc_id)),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            row = self._conn.execute(
                "SELECT * FROM document_versions WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
        if row is None:
            raise RuntimeError("version insert succeeded but record was not found")
        return _version(row)

    def discard_unpublished_intake(
        self,
        *,
        tenant_id: str,
        intake_token: str,
        document_id: str,
        version_id: str,
        created_document: bool,
    ) -> dict[str, bool]:
        """Remove what one intake published before its job existed.

        Only rows that intake created are touched: a version is removed only
        when its metadata carries ``intake_token`` (a deduplicated version
        another intake made is left alone), and the document only when this
        intake created it, it carries the same token and no version remains.
        The caller has proven no job exists for the intake. The document's
        current version falls back to its newest remaining version.
        """
        tenant = _required(tenant_id, "tenant_id")
        token = _required(intake_token, "intake_token")
        removed = {"version": False, "document": False}
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if version_id:
                    row = self._conn.execute(
                        "SELECT document_id, metadata_json FROM document_versions WHERE tenant_id = ? AND id = ?",
                        (tenant, str(version_id)),
                    ).fetchone()
                    if row is not None and _decode_json(row["metadata_json"]).get("intake_token") == token:
                        self._conn.execute(
                            "DELETE FROM document_versions WHERE tenant_id = ? AND id = ?",
                            (tenant, str(version_id)),
                        )
                        newest = self._conn.execute(
                            """SELECT id FROM document_versions WHERE tenant_id = ? AND document_id = ?
                            ORDER BY version_number DESC LIMIT 1""",
                            (tenant, row["document_id"]),
                        ).fetchone()
                        self._conn.execute(
                            "UPDATE documents SET current_version_id = ?, updated_at = ? WHERE tenant_id = ? AND id = ?",
                            (newest["id"] if newest is not None else None, _now(), tenant, row["document_id"]),
                        )
                        removed["version"] = True
                if created_document and document_id:
                    doc = self._conn.execute(
                        "SELECT metadata_json FROM documents WHERE tenant_id = ? AND id = ?",
                        (tenant, str(document_id)),
                    ).fetchone()
                    remaining = self._conn.execute(
                        "SELECT COUNT(*) AS n FROM document_versions WHERE tenant_id = ? AND document_id = ?",
                        (tenant, str(document_id)),
                    ).fetchone()
                    if (
                        doc is not None
                        and _decode_json(doc["metadata_json"]).get("intake_token") == token
                        and int(remaining["n"]) == 0
                    ):
                        self._conn.execute(
                            "DELETE FROM document_acl WHERE tenant_id = ? AND document_id = ?",
                            (tenant, str(document_id)),
                        )
                        self._conn.execute(
                            "DELETE FROM documents WHERE tenant_id = ? AND id = ?",
                            (tenant, str(document_id)),
                        )
                        removed["document"] = True
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return removed

    def get_version(
        self,
        *,
        tenant_id: str,
        version_id: VersionId,
        actor_id: str | None = None,
    ) -> VersionRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = VersionId(version_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM document_versions WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
            if row is not None and actor_id is not None:
                self._require_access_locked(
                    tenant, DocumentId(row["document_id"]), actor_id, "read"
                )
        return _version(row) if row is not None else None

    def list_versions(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str | None = None,
    ) -> list[VersionRecord]:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        with self._lock:
            if actor_id is not None:
                self._require_access_locked(tenant, identifier, actor_id, "read")
            rows = self._conn.execute(
                """
                SELECT * FROM document_versions
                WHERE tenant_id = ? AND document_id = ?
                ORDER BY version_number
                """,
                (tenant, str(identifier)),
            ).fetchall()
        return [_version(row) for row in rows]

    def record_indexed_version(
        self,
        *,
        tenant_id: str,
        library_id: str,
        document_id: DocumentId,
        version_id: VersionId,
        chunks: list[Any],
        still_published: StillSearchable | None = None,
        publication: str = "",
        index_sequence: int = 0,
    ) -> list[DocumentChunkRecord]:
        """Atomically record citation metadata and activate one indexed version.

        *still_published* (a publication's record) is asked, inside the
        transaction that writes, which of the chunk ids the library holds
        now -- under *publication*, the token the library holds them under
        (:data:`PUBLICATION_COLUMN`), recorded with every row: unless it
        holds every one under it, nothing is recorded
        (:class:`PublicationNotHeld`). An unindex's mark of the document
        asks the library inside its own write transaction, so whichever
        comes first, no record is left for chunks the library lost, and a
        replay held back past a newer publication never names the older one
        (the ninth re-check). *index_sequence* is the publication's place in
        the document's order (:data:`SEQUENCE_COLUMN`). Inside the
        document's hold (:meth:`holding_document_index`) the write is a
        savepoint of it."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        version = VersionId(version_id)
        if not chunks:
            raise ValueError("at least one chunk is required")
        if still_published is not None and not self._held():
            raise DocumentNotHeld("a publication's record is written only inside the document's hold")
        now = _now()
        with self._write_transaction():
            version_row = self._conn.execute(
                """SELECT source_sha256 FROM document_versions
                   WHERE tenant_id = ? AND document_id = ? AND id = ?""",
                (tenant, str(document), str(version)),
            ).fetchone()
            if version_row is None:
                raise DocumentAccessError("document version is unavailable in this tenant")
            if still_published is not None:
                require_still_published(still_published, chunks)
            self._conn.execute(
                """UPDATE document_chunks SET active = 0, updated_at = ?
                   WHERE tenant_id = ? AND library_id = ? AND document_id = ?""",
                (now, tenant, library, str(document)),
            )
            self._conn.execute(
                """DELETE FROM document_chunks
                   WHERE tenant_id = ? AND library_id = ? AND version_id = ?""",
                (tenant, library, str(version)),
            )
            for item in chunks:
                if (
                    str(item.document_id) != str(document)
                    or str(item.version_id) != str(version)
                    or item.source_sha256 != version_row["source_sha256"]
                ):
                    raise ValueError("chunk provenance does not match the stored version")
                provenance = {
                    "parser": item.parser,
                    "parser_version": item.parser_version,
                }
                self._conn.execute(
                    """INSERT INTO document_chunks
                       (id, tenant_id, library_id, document_id, version_id,
                        source_url, source_sha256, chunk_index, chunk_hash,
                        page_start, page_end, block_ids_json, block_hashes_json,
                        coordinates_json, provenance_json, metadata_json,
                        index_status, active, created_at, updated_at, publication, index_sequence)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                               'indexed', 1, ?, ?, ?, ?)""",
                    (
                        item.chunk_id,
                        tenant,
                        library,
                        str(document),
                        str(version),
                        item.source_url,
                        item.source_sha256,
                        int(item.chunk_index),
                        item.chunk_hash,
                        int(item.page_start),
                        int(item.page_end),
                        json.dumps(list(item.block_ids), separators=(",", ":")),
                        json.dumps(list(item.block_hashes), separators=(",", ":")),
                        json.dumps(
                            list(item.coordinates),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        _json_object(provenance),
                        _json_object(item.metadata),
                        now,
                        now,
                        str(publication or ""),
                        int(index_sequence),
                    ),
                )
        return self.list_document_chunks(
            tenant_id=tenant,
            library_id=library,
            document_id=document,
            version_id=version,
            include_inactive=True,
        )

    def list_document_chunks(
        self,
        *,
        tenant_id: str,
        library_id: str,
        document_id: DocumentId,
        version_id: VersionId | None = None,
        include_inactive: bool = False,
    ) -> list[DocumentChunkRecord]:
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        clauses = ["tenant_id = ?", "library_id = ?", "document_id = ?"]
        params: list[str] = [tenant, library, str(document)]
        if version_id is not None:
            clauses.append("version_id = ?")
            params.append(str(VersionId(version_id)))
        if not include_inactive:
            clauses.extend(["active = 1", "index_status = 'indexed'"])
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT * FROM document_chunks
                    WHERE {' AND '.join(clauses)}
                    ORDER BY version_id, chunk_index""",
                params,
            ).fetchall()
        return [_chunk(row) for row in rows]

    def tombstone_document_chunks(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        library_id: str | None = None,
        still_searchable: StillSearchable | None = None,
        index_sequence: int = 0,
    ) -> int:
        """Mark local index metadata unavailable before document blob GC.

        *still_searchable* (with *library_id*: an unindex) is asked, inside
        the transaction that marks, which of the rows' chunk ids the library
        holds searchable now; those rows stay. A publication of the document
        made after the unindex's Knowledge write -- back into the library,
        or into one made again under its id -- keeps its record as the
        library keeps its chunks, and one recorded meanwhile waits for this
        transaction (recheck 4, X1). *index_sequence* (an unindex's) is the
        withdrawal's place in the document's order, kept on every row it
        marks: the evidence a reconcile orders a restored library by
        (:data:`SEQUENCE_COLUMN`). Returns the rows marked."""
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        if still_searchable is not None:
            return self._tombstone_unless_searchable(
                tenant, document, _required(library_id or "", "library_id"), still_searchable,
                int(index_sequence))
        library_clause = ""
        params: list[Any] = [_now(), tenant, str(document)]
        if library_id is not None:
            library_clause = " AND library_id = ?"
            params.append(_required(library_id, "library_id"))
        with self._lock:
            cursor = self._conn.execute(
                f"""UPDATE document_chunks
                   SET active = 0, index_status = 'tombstoned', updated_at = ?
                   WHERE tenant_id = ? AND document_id = ?
                     AND index_status != 'tombstoned'{library_clause}""",
                params,
            )
        return cursor.rowcount

    def _tombstone_unless_searchable(self, tenant: str, document: DocumentId, library: str,
                                     still_searchable: StillSearchable, index_sequence: int = 0) -> int:
        """:meth:`tombstone_document_chunks` with *still_searchable*: the
        rows read, the library asked and the rows it does not hold marked,
        in one write transaction -- a reader that fails marks nothing. Only
        inside the document's hold (:class:`DocumentNotHeld`)."""
        if not self._held():
            raise DocumentNotHeld("an unindex's mark is written only inside the document's hold")
        with self._write_transaction():
            rows = [str(row["id"]) for row in self._conn.execute(
                """SELECT id FROM document_chunks
                   WHERE tenant_id = ? AND library_id = ? AND document_id = ?
                     AND index_status != 'tombstoned'""",
                (tenant, library, str(document)),
            ).fetchall()]
            kept = set(still_searchable(rows)) if rows else set()
            now = _now()
            cursor = self._conn.executemany(
                """UPDATE document_chunks
                   SET active = 0, index_status = 'tombstoned', updated_at = ?,
                       index_sequence = CASE WHEN ? > 0 THEN ? ELSE index_sequence END
                   WHERE tenant_id = ? AND library_id = ? AND document_id = ? AND id = ?
                     AND index_status != 'tombstoned'""",
                [(now, index_sequence, index_sequence, tenant, library, str(document), row)
                 for row in rows if row not in kept],
            )
            marked = max(cursor.rowcount, 0)
            # Closed before the savepoint ends: Python 3.11 keeps an
            # executemany cursor's statement, and a connection closed after
            # a refused rollback (_rollback_or_reopen) stays open, holding
            # the write lock, while any statement of it lives -- here, while
            # the error's traceback keeps this frame.
            cursor.close()
        return marked

    def while_index_record_held(self, *, tenant_id: str, library_id: str, document_id: DocumentId,
                                act: Callable[[IndexRecord], Any]) -> Any:
        """Call *act* with what this store records as searchable for the
        document in the library (:class:`IndexRecord`: the version, its chunk
        ids, their publication and its order), inside the document's hold
        (:meth:`holding_document_index`, joined when this thread holds it):
        no record or mark of it can be written meanwhile, by any process.
        Returns what *act* returns. Writes nothing here. The undo of a
        publication whose record failed decides here what the library holds
        for the document (``documents.knowledge``)."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        with self.holding_document_index(tenant_id=tenant, document_id=document):
            recorded = IndexRecord.of_rows(tuple(row) for row in self._conn.execute(
                """SELECT version_id, id, publication, index_sequence FROM document_chunks
                   WHERE tenant_id = ? AND library_id = ? AND document_id = ?
                     AND active = 1 AND index_status = 'indexed'""",
                (tenant, library, str(document)),
            ).fetchall())
            return act(recorded)

    def withdrawn_index_sequence(self, *, tenant_id: str, library_id: str, document_id: DocumentId) -> int:
        """The latest withdrawal of the document from the library this store
        holds evidence of: the highest place in the document's order on a
        row an unindex marked (:meth:`tombstone_document_chunks`); 0: none
        known. The reconcile takes a restored library's older copy of the
        document out by it."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        with self._lock:
            row = self._conn.execute(
                """SELECT COALESCE(MAX(index_sequence), 0) FROM document_chunks
                   WHERE tenant_id = ? AND library_id = ? AND document_id = ?
                     AND index_status = 'tombstoned'""",
                (tenant, library, str(document)),
            ).fetchone()
        return int(row[0] or 0)

    def active_index_entries(self) -> list[tuple[str, str, str, str]]:
        """Every ``(tenant, library, document, version)`` this store records
        as searchable: what the knowledge index must hold."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT DISTINCT tenant_id, library_id, document_id, version_id
                   FROM document_chunks WHERE active = 1 AND index_status = 'indexed'
                   ORDER BY tenant_id, library_id, document_id"""
            ).fetchall()
        return [(str(r["tenant_id"]), str(r["library_id"]), str(r["document_id"]), str(r["version_id"]))
                for r in rows]

    def active_index_chunk_ids(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """The chunk ids this store records as searchable, by
        ``(tenant, library, document, version)``: the index reconcile
        compares them with the library's (a version published again with
        other chunk sizes holds other chunks under the same version)."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT tenant_id, library_id, document_id, version_id, id
                   FROM document_chunks WHERE active = 1 AND index_status = 'indexed'"""
            ).fetchall()
        return _chunk_ids_by_entry(tuple(row) for row in rows)

    def active_index_publications(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """The publications this store's records name, by ``(tenant,
        library, document, version)``: the index reconcile compares them
        with the ones the library holds the version under (the ninth
        re-check: equal chunk ids under another publication read as
        agreement)."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT tenant_id, library_id, document_id, version_id, publication
                   FROM document_chunks WHERE active = 1 AND index_status = 'indexed'"""
            ).fetchall()
        return _chunk_ids_by_entry(tuple(row) for row in rows)

    def indexed_document_ids(self, *, tenant_id: str, library_id: str) -> tuple[str, ...]:
        """The documents this store records as searchable in the library:
        what a library delete must still tell the Documents platform about
        besides the documents the library holds searchable -- one whose
        unindex took its chunks out and whose mark of this record failed
        (the eighth re-check: a retried delete reported itself complete and
        left the record, which put the text into a library made again under
        the id)."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        with self._lock:
            rows = self._conn.execute(
                """SELECT DISTINCT document_id FROM document_chunks
                   WHERE tenant_id = ? AND library_id = ? AND active = 1 AND index_status = 'indexed'
                   ORDER BY document_id""",
                (tenant, library),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def list_indexed_libraries(
        self, *, tenant_id: str, document_id: DocumentId
    ) -> tuple[str, ...]:
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        with self._lock:
            rows = self._conn.execute(
                """SELECT DISTINCT library_id FROM document_chunks
                   WHERE tenant_id = ? AND document_id = ?
                     AND active = 1 AND index_status = 'indexed'
                   ORDER BY library_id""",
                (tenant, str(document)),
            ).fetchall()
        return tuple(row["library_id"] for row in rows)

    def create_artifact(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        version_id: VersionId,
        actor_id: str,
        blob_id: BlobId,
        artifact_type: str,
        metadata: Mapping[str, Any] | None = None,
        artifact_id: ArtifactId | None = None,
    ) -> ArtifactRecord:
        tenant = _required(tenant_id, "tenant_id")
        doc_id = DocumentId(document_id)
        ver_id = VersionId(version_id)
        actor = _required(actor_id, "actor_id")
        blob_identifier = BlobId(blob_id)
        kind = _required(artifact_type, "artifact_type")
        identifier = ArtifactId(artifact_id) if artifact_id else new_artifact_id()
        with self._lock:
            self._require_access_locked(tenant, doc_id, actor, "write")
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                version_row = self._conn.execute(
                    """
                    SELECT 1 FROM document_versions
                    WHERE tenant_id = ? AND id = ? AND document_id = ?
                    """,
                    (tenant, str(ver_id), str(doc_id)),
                ).fetchone()
                blob_row = self._conn.execute(
                    "SELECT 1 FROM document_blobs WHERE tenant_id = ? AND id = ?",
                    (tenant, str(blob_identifier)),
                ).fetchone()
                if version_row is None or blob_row is None:
                    raise ValueError("version or blob is unavailable in this tenant")
                existing = self._conn.execute(
                    """
                    SELECT * FROM document_artifacts
                    WHERE tenant_id = ? AND version_id = ? AND artifact_type = ? AND blob_id = ?
                    """,
                    (tenant, str(ver_id), kind, str(blob_identifier)),
                ).fetchone()
                if existing is not None:
                    self._conn.execute("COMMIT")
                    return _artifact(existing)
                self._require_blob_quota_locked(tenant, blob_identifier)
                self._conn.execute(
                    """
                    INSERT INTO document_artifacts
                        (id, tenant_id, document_id, version_id, blob_id,
                         artifact_type, metadata_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(identifier),
                        tenant,
                        str(doc_id),
                        str(ver_id),
                        str(blob_identifier),
                        kind,
                        _json_object(metadata),
                        _now(),
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            row = self._conn.execute(
                "SELECT * FROM document_artifacts WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
        if row is None:
            raise RuntimeError("artifact insert succeeded but record was not found")
        return _artifact(row)

    def get_artifact(
        self,
        *,
        tenant_id: str,
        artifact_id: ArtifactId,
        actor_id: str | None = None,
    ) -> ArtifactRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = ArtifactId(artifact_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM document_artifacts WHERE tenant_id = ? AND id = ?",
                (tenant, str(identifier)),
            ).fetchone()
            if row is not None and actor_id is not None:
                self._require_access_locked(
                    tenant, DocumentId(row["document_id"]), actor_id, "read"
                )
        return _artifact(row) if row is not None else None

    def list_artifacts(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        version_id: VersionId | None = None,
    ) -> list[ArtifactRecord]:
        """List a document's artifacts (newest first), optionally by version."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        clauses = ["tenant_id = ?", "document_id = ?"]
        params: list[str] = [tenant, str(identifier)]
        if version_id is not None:
            clauses.append("version_id = ?")
            params.append(str(VersionId(version_id)))
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM document_artifacts
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC, id DESC
                """,
                params,
            ).fetchall()
        return [_artifact(row) for row in rows]

    def tombstone_document(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
        reason: str,
    ) -> TombstoneRecord:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        normalized_reason = _required(reason, "reason")
        tombstone_id = str(new_artifact_id())
        now = _now()
        with self._lock:
            # Write-capable actors (owner or write ACL) may soft-delete; strict
            # owner-only blocked legitimate single-user deletes when actor
            # resolution differed slightly between list and mutate paths.
            self._require_access_locked(tenant, identifier, actor, "write")
            # Its own transaction, or a savepoint of the document's hold: a
            # delete holds it from reading the libraries to here
            # (``DocumentService.delete_document``).
            with self._write_transaction():
                self._conn.execute(
                    """
                    UPDATE documents SET deleted_at = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ? AND deleted_at IS NULL
                    """,
                    (now, now, tenant, str(identifier)),
                )
                self._conn.execute(
                    """
                    INSERT INTO document_tombstones
                        (id, tenant_id, document_id, deleted_by, reason, deleted_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (tenant_id, document_id) DO NOTHING
                    """,
                    (tombstone_id, tenant, str(identifier), actor, normalized_reason, now),
                )
                self._conn.execute(
                    """UPDATE document_chunks
                       SET active = 0, index_status = 'tombstoned', updated_at = ?
                       WHERE tenant_id = ? AND document_id = ?""",
                    (now, tenant, str(identifier)),
                )
            row = self._conn.execute(
                """
                SELECT * FROM document_tombstones
                WHERE tenant_id = ? AND document_id = ?
                """,
                (tenant, str(identifier)),
            ).fetchone()
        if row is None:
            raise RuntimeError("tombstone insert succeeded but record was not found")
        return TombstoneRecord(
            id=row["id"],
            tenant_id=row["tenant_id"],
            document_id=DocumentId(row["document_id"]),
            deleted_by=row["deleted_by"],
            reason=row["reason"],
            deleted_at=row["deleted_at"],
        )

    def tenant_referenced_blob_bytes(self, *, tenant_id: str) -> int:
        """Return unique bytes referenced by this tenant's versions/artifacts."""
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COALESCE(SUM(byte_size), 0) AS total
                FROM (
                    SELECT b.sha256, b.storage_kind, MAX(b.byte_size) AS byte_size
                    FROM document_blobs b
                    JOIN (
                        SELECT source_blob_id AS blob_id
                        FROM document_versions WHERE tenant_id = ?
                        UNION
                        SELECT blob_id
                        FROM document_artifacts WHERE tenant_id = ?
                    ) refs ON refs.blob_id = b.id
                    WHERE b.tenant_id = ?
                    GROUP BY b.sha256, b.storage_kind
                )
                """,
                (tenant, tenant, tenant),
            ).fetchone()
        return int(row["total"])

    def tenant_references_sha256(
        self,
        *,
        tenant_id: str,
        sha256: str,
        storage_kind: str | None = None,
    ) -> bool:
        """Return whether the tenant already references this physical content."""
        tenant = _required(tenant_id, "tenant_id")
        digest = _sha256(sha256)
        if storage_kind is not None and storage_kind not in _BLOB_KINDS:
            raise ValueError(f"invalid storage kind: {storage_kind!r}")
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1
                FROM document_blobs b
                WHERE b.tenant_id = ? AND b.sha256 = ?
                  AND (? IS NULL OR b.storage_kind = ?)
                  AND b.id IN (
                    SELECT source_blob_id FROM document_versions WHERE tenant_id = ?
                    UNION
                    SELECT blob_id FROM document_artifacts WHERE tenant_id = ?
                )
                LIMIT 1
                """,
                (tenant, digest, storage_kind, storage_kind, tenant, tenant),
            ).fetchone()
        return row is not None

    def _require_blob_quota_locked(self, tenant_id: str, blob_id: BlobId) -> None:
        blob_row = self._conn.execute(
            """
            SELECT sha256, storage_kind, byte_size
            FROM document_blobs
            WHERE tenant_id = ? AND id = ?
            """,
            (tenant_id, str(blob_id)),
        ).fetchone()
        if blob_row is None:
            raise ValueError("blob is unavailable in this tenant")
        already_referenced = self.tenant_references_sha256(
            tenant_id=tenant_id,
            sha256=blob_row["sha256"],
            storage_kind=blob_row["storage_kind"],
        )
        if already_referenced:
            return
        prospective = (
            self.tenant_referenced_blob_bytes(tenant_id=tenant_id)
            + int(blob_row["byte_size"])
        )
        quota = _space_quota(tenant_id, self._tenant_quota_bytes)
        if prospective > quota:
            raise ValueError(
                f"tenant blob quota exceeded: {prospective} > {quota}"
            )

    def _require_owner_locked(
        self, tenant_id: str, document_id: DocumentId, actor_id: str
    ) -> None:
        row = self._conn.execute(
            """
            SELECT 1 FROM documents
            WHERE tenant_id = ? AND id = ? AND owner_id = ? AND deleted_at IS NULL
            """,
            (tenant_id, str(document_id), actor_id),
        ).fetchone()
        if row is None:
            raise DocumentAccessError("document is unavailable or actor is not its owner")

    def _require_access_locked(
        self,
        tenant_id: str,
        document_id: DocumentId,
        actor_id: str,
        permission: str,
    ) -> None:
        actor = _required(actor_id, "actor_id")
        row = self._conn.execute(
            """
            SELECT d.owner_id, a.permission
            FROM documents d
            LEFT JOIN document_acl a
              ON a.tenant_id = d.tenant_id
             AND a.document_id = d.id
             AND a.principal_id = ?
            WHERE d.tenant_id = ? AND d.id = ? AND d.deleted_at IS NULL
            """,
            (actor, tenant_id, str(document_id)),
        ).fetchone()
        if row is None:
            raise DocumentAccessError("document is unavailable")
        if row["owner_id"] == actor:
            return
        granted = row["permission"]
        allowed = _ACL_COVERS[permission]
        if granted not in allowed:
            raise DocumentAccessError("actor does not have the required document permission")

    def gc_mark(
        self,
        *,
        tombstone_cutoff: str,
        rejected_cutoff: str,
        dead_cutoff: str,
    ) -> dict[str, Any]:
        """Authoritative live reference sets for garbage collection, for the
        install and per tenant (``gc_marks_from_rows``)."""
        with self._lock:
            has_jobs = (
                self._conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_jobs'"
                ).fetchone()
                is not None
            )
            if has_jobs:
                sources = [
                    (row["tenant_id"], row["source_sha256"])
                    for row in self._conn.execute(
                        """
                        SELECT DISTINCT v.tenant_id AS tenant_id, v.source_sha256 AS source_sha256
                        FROM document_versions v
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                          AND NOT (
                            v.id <> COALESCE(d.current_version_id, '')
                            AND EXISTS (
                              SELECT 1 FROM document_jobs j
                              WHERE j.tenant_id = v.tenant_id AND j.version_id = v.id
                            )
                            AND NOT EXISTS (
                              SELECT 1 FROM document_jobs j
                              WHERE j.tenant_id = v.tenant_id AND j.version_id = v.id
                                AND (
                                  j.state NOT IN ('rejected', 'dead_letter', 'cancelled')
                                  OR (j.state = 'rejected' AND j.updated_at >= ?)
                                  OR (j.state = 'dead_letter' AND j.updated_at >= ?)
                                )
                            )
                          )
                        """,
                        (tombstone_cutoff, rejected_cutoff, dead_cutoff),
                    ).fetchall()
                ]
            else:
                sources = [
                    (row["tenant_id"], row["source_sha256"])
                    for row in self._conn.execute(
                        """
                        SELECT DISTINCT v.tenant_id AS tenant_id, v.source_sha256 AS source_sha256
                        FROM document_versions v
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                        """,
                        (tombstone_cutoff,),
                    ).fetchall()
                ]
            artifacts = [
                (row["tenant_id"], row["sha256"])
                for row in self._conn.execute(
                    """
                    SELECT DISTINCT a.tenant_id AS tenant_id, b.sha256 AS sha256
                    FROM document_artifacts a
                    JOIN document_blobs b
                      ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                    JOIN documents d
                      ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                    """,
                    (tombstone_cutoff,),
                ).fetchall()
            ]
            versions = [
                (row["tenant_id"], row["document_id"], row["id"])
                for row in self._conn.execute(
                    """
                    SELECT v.tenant_id AS tenant_id, v.id AS id, v.document_id AS document_id
                    FROM document_versions v
                    JOIN documents d
                      ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                    """,
                    (tombstone_cutoff,),
                ).fetchall()
            ]
            referenced_blob_ids = {
                row["blob_id"]
                for row in self._conn.execute(
                    """
                    SELECT source_blob_id AS blob_id FROM document_versions
                    UNION
                    SELECT blob_id AS blob_id FROM document_artifacts
                    """
                ).fetchall()
            }
        return gc_marks_from_rows(sources, artifacts, versions, referenced_blob_ids)

    def gc_is_live_reference(
        self, *, kind: str, sha: str, tenant_ids: Iterable[str] | None = None,
    ) -> bool:
        """A live row still names *sha* -- of one of *tenant_ids* when given
        (the tenants whose space folder holds the file), else of any."""
        tenants = None if tenant_ids is None else sorted({str(t) for t in tenant_ids})
        if tenants is not None and not tenants:
            return False
        only = "" if tenants is None else f" AND b.tenant_id IN ({','.join('?' * len(tenants))})"
        with self._lock:
            if kind == "artifacts":
                row = self._conn.execute(
                    f"""
                    SELECT 1
                    FROM document_artifacts a
                    JOIN document_blobs b
                      ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                    JOIN documents d
                      ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                    WHERE b.sha256 = ? AND b.storage_kind = 'artifacts'
                      AND d.deleted_at IS NULL{only}
                    LIMIT 1
                    """,  # noqa: S608 - placeholders only
                    (sha, *(tenants or ())),
                ).fetchone()
                return row is not None
            if kind == "originals":
                row = self._conn.execute(
                    f"""
                    SELECT 1
                    FROM document_versions v
                    JOIN document_blobs b
                      ON b.id = v.source_blob_id AND b.tenant_id = v.tenant_id
                    JOIN documents d
                      ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                    WHERE b.sha256 = ? AND d.deleted_at IS NULL{only}
                    LIMIT 1
                    """,  # noqa: S608 - placeholders only
                    (sha, *(tenants or ())),
                ).fetchone()
                return row is not None
        return False

    def gc_old_unreferenced_blob_ids(
        self, *, cutoff_iso: str, referenced: set[Any], limit: int
    ) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM document_blobs WHERE created_at < ? ORDER BY created_at ASC",
                (cutoff_iso,),
            ).fetchall()
        out: list[str] = []
        for r in rows:
            bid = r["id"]
            if bid not in referenced:
                out.append(bid)
            if len(out) >= max(0, int(limit)):
                break
        return out

    def gc_delete_blob_ids(self, ids: list[str]) -> int:
        deleted = 0
        with self._lock:
            for blob_id in ids:
                try:
                    self._conn.execute("DELETE FROM document_blobs WHERE id = ?", (blob_id,))
                    deleted += 1
                except Exception:
                    logger.debug("[documents.repository] blob row delete failed", exc_info=True)
        return deleted


def _space_quota(tenant_id: str, install_value: int) -> int:
    """A tenant's documents quota: its space's own limit once Spaces is
    enforced (Spaces S2-08, ``spaces.space_limits``), else the install's one
    value for every tenant (``documents.quotas.tenant_bytes``), as before."""
    from kazma_core.spaces.space_limits import documents_bytes

    return documents_bytes(tenant_id, install_value)
