"""Postgres multi-replica document **metadata** repository.

Mirrors the public surface of :class:`~kazma_core.documents.repository.DocumentRepository`
so ingestion/API can run with shared state across replicas when
``KAZMA_DOCUMENTS_METADATA_BACKEND=postgres`` (or ``auto`` with Postgres jobs).

Uses the shared ``get_pool()`` connection pool (same as job claims). Content
blobs remain on the content-addressed filesystem; only relational metadata
moves to Postgres.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from kazma_core.spaces.row_work import install_statements

from .models import (
    ArtifactId,
    BlobId,
    DocumentId,
    VersionId,
    new_artifact_id,
    new_blob_id,
    new_document_id,
    new_version_id,
)
from .repository import (
    ArtifactRecord,
    BlobRecord,
    DocumentAccessError,
    DocumentChunkRecord,
    DocumentNotHeld,
    DocumentRecord,
    IndexRecord,
    IndexTransaction,
    StillSearchable,
    TombstoneRecord,
    VersionRecord,
    _ACL_COVERS,
    _ACL_PERMISSIONS,
    _BLOB_KINDS,
    _chunk_ids_by_entry,
    _decode_json,
    gc_marks_from_rows,
    _json_object,
    _required,
    _sha256,
    require_still_published,
)

logger = logging.getLogger(__name__)

__all__ = [
    "PostgresDocumentRepository",
    "resolve_document_repository",
    "document_metadata_backend_name",
]

_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    title TEXT NOT NULL,
    current_version_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id)
);
CREATE TABLE IF NOT EXISTS document_blobs (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    storage_kind TEXT NOT NULL CHECK (storage_kind IN ('quarantine', 'originals', 'artifacts')),
    created_at TIMESTAMPTZ NOT NULL,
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
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, document_id, version_number),
    UNIQUE (tenant_id, document_id, source_sha256)
);
CREATE TABLE IF NOT EXISTS document_artifacts (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    blob_id TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, version_id, artifact_type, blob_id)
);
CREATE TABLE IF NOT EXISTS document_acl (
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    permission TEXT NOT NULL CHECK (permission IN ('read', 'write', 'owner')),
    granted_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, document_id, principal_id)
);
CREATE TABLE IF NOT EXISTS document_tombstones (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    deleted_by TEXT NOT NULL,
    reason TEXT NOT NULL,
    deleted_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (tenant_id, document_id)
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
    index_status TEXT NOT NULL CHECK (index_status IN ('indexed', 'failed', 'tombstoned')),
    active BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, library_id, id),
    UNIQUE (tenant_id, library_id, version_id, chunk_index)
);
-- The Knowledge publication a row records (repository.PUBLICATION_COLUMN).
ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS publication TEXT NOT NULL DEFAULT '';
-- The document's index order: its counter, and each row's place in it
-- (repository.SEQUENCE_COLUMN).
ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS index_sequence BIGINT NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS index_sequence BIGINT NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS document_audit_events (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    action TEXT NOT NULL,
    outcome TEXT NOT NULL,
    actor_id TEXT,
    workspace_id TEXT,
    document_id TEXT,
    version_id TEXT,
    job_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pg_documents_tenant_updated ON documents(tenant_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_pg_versions_tenant_document ON document_versions(tenant_id, document_id, version_number);
CREATE INDEX IF NOT EXISTS idx_pg_blobs_tenant_sha ON document_blobs(tenant_id, sha256);
CREATE INDEX IF NOT EXISTS idx_pg_audit_tenant_id ON document_audit_events(tenant_id, id DESC);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _as_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:  # noqa: BLE001
        return {k: row[k] for k in row.keys()}  # type: ignore[index]


def _document(row: Any) -> DocumentRecord:
    r = _as_dict(row)
    return DocumentRecord(
        id=DocumentId(r["id"]),
        tenant_id=r["tenant_id"],
        owner_id=r["owner_id"],
        title=r["title"],
        current_version_id=(
            VersionId(r["current_version_id"]) if r.get("current_version_id") else None
        ),
        metadata=_decode_json(r.get("metadata_json") or "{}"),
        created_at=str(r["created_at"]),
        updated_at=str(r["updated_at"]),
        deleted_at=str(r["deleted_at"]) if r.get("deleted_at") else None,
    )


def _blob(row: Any) -> BlobRecord:
    r = _as_dict(row)
    return BlobRecord(
        id=BlobId(r["id"]),
        tenant_id=r["tenant_id"],
        sha256=r["sha256"],
        byte_size=int(r["byte_size"]),
        storage_kind=r["storage_kind"],
        created_at=str(r["created_at"]),
    )


def _version(row: Any) -> VersionRecord:
    r = _as_dict(row)
    return VersionRecord(
        id=VersionId(r["id"]),
        tenant_id=r["tenant_id"],
        document_id=DocumentId(r["document_id"]),
        version_number=int(r["version_number"]),
        source_blob_id=BlobId(r["source_blob_id"]),
        source_sha256=r["source_sha256"],
        original_filename=r["original_filename"],
        mime_type=r["mime_type"],
        metadata=_decode_json(r.get("metadata_json") or "{}"),
        created_at=str(r["created_at"]),
    )


def _artifact(row: Any) -> ArtifactRecord:
    r = _as_dict(row)
    return ArtifactRecord(
        id=ArtifactId(r["id"]),
        tenant_id=r["tenant_id"],
        document_id=DocumentId(r["document_id"]),
        version_id=VersionId(r["version_id"]),
        blob_id=BlobId(r["blob_id"]),
        artifact_type=r["artifact_type"],
        metadata=_decode_json(r.get("metadata_json") or "{}"),
        created_at=str(r["created_at"]),
    )


def _chunk(row: Any) -> DocumentChunkRecord:
    r = _as_dict(row)
    return DocumentChunkRecord(
        id=r["id"],
        tenant_id=r["tenant_id"],
        library_id=r["library_id"],
        document_id=DocumentId(r["document_id"]),
        version_id=VersionId(r["version_id"]),
        source_url=r["source_url"],
        source_sha256=r["source_sha256"],
        chunk_index=int(r["chunk_index"]),
        chunk_hash=r["chunk_hash"],
        page_start=int(r["page_start"]),
        page_end=int(r["page_end"]),
        block_ids=tuple(json.loads(r["block_ids_json"])),
        block_hashes=tuple(json.loads(r["block_hashes_json"])),
        coordinates=tuple(json.loads(r["coordinates_json"])),
        provenance=dict(json.loads(r["provenance_json"])),
        metadata=dict(json.loads(r["metadata_json"])),
        index_status=r["index_status"],
        active=bool(r["active"]),
        created_at=str(r["created_at"]),
        updated_at=str(r["updated_at"]),
        publication=str(r.get("publication") or ""),
        index_sequence=int(r.get("index_sequence") or 0),
    )


def _cell(row: Any, name: str, index: int) -> Any:
    """One column of a row by its name: the pool's connections answer dict
    rows, a plain psycopg connection tuples. The GC mark read every row by
    position, so on a Postgres catalog every pass failed at the mark with a
    ``KeyError`` and collected nothing (2026-11, found by FA-205's test)."""
    return row[name] if isinstance(row, dict) else row[index]


#: The document holds each thread has open (``holding_document_index``), by
#: ``(pool, tenant, document)`` -> ``(connection, cursor)``: shared by every
#: repository on the pool, so a second one on the same thread joins the hold
#: instead of waiting forever on its own advisory lock.
_HOLDS = threading.local()


def _open_holds() -> dict[tuple[int, str, str], tuple[Any, Any]]:
    opened = getattr(_HOLDS, "open", None)
    if opened is None:
        opened = _HOLDS.open = {}
    return opened


def _held_connection(pool: Any) -> Any:
    """The connection of the latest hold this thread has open on *pool*, or None."""
    held = [conn for (pool_id, _tenant, _document), (conn, _cur) in _open_holds().items() if pool_id == id(pool)]
    return held[-1] if held else None


class _JoinedConnection:
    """A hold's connection lent to one statement group of the repository
    inside it: its own savepoint (the caller's ``transaction()``), its commit
    and rollback the hold's to make -- here they do nothing, and a failure
    raised out of the group rolls back to its savepoint."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def commit(self) -> None:
        """The hold commits once its decision is made."""

    def rollback(self) -> None:
        """The savepoint the group runs in is rolled back by its failure."""


class _HoldingPool:
    """The pool as the repository checks connections out of it: inside a
    document hold this thread has open, the hold's own connection, each
    group in a savepoint of it. A second checkout of the same space in one
    context is refused once Spaces' second lock is armed (row_security,
    ``_NestedSpaceCheckout``), and another connection of this thread could
    wait for the hold's own locks."""

    def __init__(self, pool: Any) -> None:
        self.raw = pool

    def __getattr__(self, name: str) -> Any:
        return getattr(self.raw, name)

    @contextmanager
    def connection(self, **kwargs: Any) -> Iterator[Any]:
        held = _held_connection(self.raw)
        if held is None:
            with self.raw.connection(**kwargs) as conn:
                yield conn
            return
        with held.transaction():
            yield _JoinedConnection(held)


def _lock_document_index(cur: Any, tenant: str, document: DocumentId) -> None:
    """Serialize, for one document, a publication's record of its chunks
    with an unindex's mark of that record: a transaction-scoped advisory
    lock, taken first by both. Row locks alone do not: a document's first
    record in a library inserts rows the mark cannot see or lock, so a mark
    found nothing, the record landed after it, and was left for chunks the
    unindex had taken out (the sixth re-check, Part 1). SQLite's write lock
    serializes the same two there."""
    cur.execute(
        "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0::bigint))",
        (f"kazma-document-index:{tenant}:{document}",),
    )


class PostgresDocumentRepository:
    """Postgres-backed document metadata (multi-replica safe)."""

    backend_name = "postgres"
    multi_replica = True

    def __init__(self, pool: Any, *, tenant_quota_bytes: int) -> None:
        if isinstance(tenant_quota_bytes, bool) or int(tenant_quota_bytes) <= 0:
            raise ValueError("tenant_quota_bytes must be a positive integer")
        #: Every checkout of this repository goes through the hold this
        #: thread has open, when it has one (:class:`_HoldingPool`).
        self._pool = _HoldingPool(pool)
        self._tenant_quota_bytes = int(tenant_quota_bytes)
        self._lock = threading.RLock()
        # Compatibility for DocumentJobRepository SQLite fallback (unused when PG jobs).
        self._conn = None  # type: ignore[assignment]
        self._ensure_schema()

    @install_statements("the document tables, made for every space")
    def _ensure_schema(self) -> None:
        from kazma_core.db.pg_schema import ensure_schema

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                ensure_schema(cur, _PG_SCHEMA)
            conn.commit()

    def close(self) -> None:
        """No-op — pool is process-owned."""

    # ── a document's index hold: one owner across processes ─────────────

    @property
    def index_transaction(self) -> IndexTransaction | None:
        return IndexTransaction.current(self._pool.raw)

    def _open_holds(self) -> dict[tuple[int, str, str], tuple[Any, Any]]:
        return _open_holds()

    def _hold_key(self, tenant: str, document: DocumentId) -> tuple[int, str, str]:
        return (id(self._pool.raw), tenant, str(document))

    def _held_cursor(self, tenant: str, document: DocumentId) -> Any:
        """This thread's hold of the document: ``(connection, cursor)``, or None."""
        return self._open_holds().get(self._hold_key(tenant, document))

    @contextmanager
    def holding_document_index(self, *, tenant_id: str, document_id: DocumentId) -> Iterator[None]:
        """Postgres twin of ``DocumentRepository.holding_document_index``:
        one transaction holding the document's advisory lock
        (:func:`_lock_document_index`, the lock a record, a mark and an undo
        take first), committed when the block ends. This store's writes
        about the document inside run on its connection, as savepoints
        (:meth:`_document_transaction`): another connection of the same
        thread would wait on the hold's own row locks. A hold of the same
        document already open on this thread is joined; one of another
        document takes its lock on the open hold's connection (a second
        checkout in one context is refused once the second lock is armed),
        until that hold ends."""
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        key = self._hold_key(tenant, document)
        opened = self._open_holds()
        if key in opened:
            yield
            return
        outer = _held_connection(self._pool.raw)
        with (
            IndexTransaction.tracking(self._pool.raw),
            self._pool.connection() as checked_out,
            checked_out.transaction(),
            checked_out.cursor() as cur,
        ):
            _lock_document_index(cur, tenant, document)
            opened[key] = (outer if outer is not None else checked_out, cur)
            try:
                yield
            finally:
                opened.pop(key, None)

    @contextmanager
    def _document_transaction(self, tenant: str, document: DocumentId, *, lock: bool = True) -> Iterator[Any]:
        """A cursor for one write about the document, whole or not at all:
        a savepoint of this thread's hold of it, or a transaction of its own
        that takes the document's lock first (*lock*)."""
        held = self._held_cursor(tenant, document)
        if held is not None:
            conn, cur = held
            with conn.transaction():
                yield cur
            return
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            if lock:
                _lock_document_index(cur, tenant, document)
            yield cur

    def next_index_sequence(self, *, tenant_id: str, document_id: DocumentId, floor: int = 0) -> int:
        """Postgres twin of ``DocumentRepository.next_index_sequence``: only
        inside the document's hold."""
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        held = self._held_cursor(tenant, document)
        if held is None:
            raise DocumentNotHeld("a document's index order moves only inside its hold")
        cur = held[1]
        cur.execute(
            """SELECT GREATEST(
                   COALESCE((SELECT index_sequence FROM documents WHERE tenant_id = %s AND id = %s), 0),
                   COALESCE((SELECT MAX(index_sequence) FROM document_chunks
                             WHERE tenant_id = %s AND document_id = %s), 0),
                   %s) + 1 AS following""",
            (tenant, str(document), tenant, str(document), int(floor)),
        )
        following = int(_cell(cur.fetchone(), "following", 0))
        cur.execute(
            "UPDATE documents SET index_sequence = %s WHERE tenant_id = %s AND id = %s",
            (following, tenant, str(document)),
        )
        return following

    def _require_access(
        self, cur: Any, tenant: str, document_id: DocumentId, actor: str, permission: str
    ) -> None:
        cur.execute(
            """
            SELECT owner_id FROM documents
            WHERE tenant_id = %s AND id = %s AND deleted_at IS NULL
            """,
            (tenant, str(document_id)),
        )
        row = cur.fetchone()
        if row is None:
            raise DocumentAccessError("document is unavailable")
        if _as_dict(row).get("owner_id") == actor:
            return
        if permission == "owner":
            raise DocumentAccessError("actor is not the document owner")
        cur.execute(
            """
            SELECT permission FROM document_acl
            WHERE tenant_id = %s AND document_id = %s AND principal_id = %s
            """,
            (tenant, str(document_id), actor),
        )
        acl = cur.fetchone()
        perm = _as_dict(acl).get("permission") if acl is not None else None
        if permission == "read" and perm in {"read", "write", "owner"}:
            return
        if permission == "write" and perm in {"write", "owner"}:
            return
        raise DocumentAccessError("document is unavailable or access denied")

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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO documents
                        (id, tenant_id, owner_id, title, metadata_json, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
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
                cur.execute(
                    "SELECT * FROM documents WHERE tenant_id = %s AND id = %s",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
            conn.commit()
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
        suffix = "" if include_deleted else " AND deleted_at IS NULL"
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT * FROM documents WHERE tenant_id = %s AND id = %s{suffix}",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
                if row is not None and actor_id is not None:
                    self._require_access(cur, tenant, identifier, actor_id, "read")
            conn.commit()
        return _document(row) if row is not None else None

    def list_documents(
        self,
        *,
        tenant_id: str,
        owner_id: str | None = None,
        include_deleted: bool = False,
    ) -> list[DocumentRecord]:
        tenant = _required(tenant_id, "tenant_id")
        clauses = ["tenant_id = %s"]
        params: list[Any] = [tenant]
        if owner_id is not None:
            clauses.append("owner_id = %s")
            params.append(_required(owner_id, "owner_id"))
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT * FROM documents WHERE {' AND '.join(clauses)} "
                    f"ORDER BY created_at, id",
                    params,
                )
                rows = cur.fetchall()
            conn.commit()
        return [_document(row) for row in rows]

    def list_documents_by_access(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        permission: str = "read",
        granted: bool = True,
    ) -> list[DocumentRecord]:
        """The SQLite repository's twin: the tenant's live documents
        *actor_id* holds *permission* on (``granted=False``: does not), in one
        joined query (audit 2026-10-26 AUD-115).

        The ACL table is the SQLite store's (``_ACL_COVERS``): an ``owner``
        ACL row covers ``owner``, so the operator's grant (§19 B4b) is not
        made again, and audited again, every minute on Postgres.
        """
        tenant = _required(tenant_id, "tenant_id")
        actor = _required(actor_id, "actor_id")
        if permission not in _ACL_PERMISSIONS:
            raise ValueError(f"invalid permission: {permission!r}")
        held = "(d.owner_id = %s OR COALESCE(a.permission, '') = ANY(%s))"
        condition = held if granted else "NOT " + held
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT d.* FROM documents d
                    LEFT JOIN document_acl a
                      ON a.tenant_id = d.tenant_id
                     AND a.document_id = d.id
                     AND a.principal_id = %s
                    WHERE d.tenant_id = %s AND d.deleted_at IS NULL
                      AND {condition}
                    ORDER BY d.created_at, d.id
                    """,
                    (actor, tenant, actor, sorted(_ACL_COVERS[permission])),
                )
                rows = cur.fetchall()
            conn.commit()
        return [_document(row) for row in rows]

    def assert_owner(
        self, *, tenant_id: str, document_id: DocumentId, actor_id: str
    ) -> None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        actor = _required(actor_id, "actor_id")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1 FROM documents
                    WHERE tenant_id = %s AND id = %s AND owner_id = %s
                      AND deleted_at IS NULL
                    """,
                    (tenant, str(identifier), actor),
                )
                row = cur.fetchone()
            conn.commit()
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
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    self._require_access(
                        cur,
                        _required(tenant_id, "tenant_id"),
                        DocumentId(document_id),
                        _required(actor_id, "actor_id"),
                        permission,
                    )
                conn.commit()
            return True
        except DocumentAccessError:
            return False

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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                self._require_access(cur, tenant, identifier, actor, "owner")
                cur.execute(
                    """
                    INSERT INTO document_acl
                        (tenant_id, document_id, principal_id, permission, granted_by, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, document_id, principal_id)
                    DO UPDATE SET permission = EXCLUDED.permission,
                                  granted_by = EXCLUDED.granted_by,
                                  created_at = EXCLUDED.created_at
                    """,
                    (tenant, str(identifier), principal, permission, actor, _now()),
                )
            conn.commit()

    def taken_out(self, *, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The tenant's documents taken out by their makers (Spaces S2-12):
        tombstones Kazma's move wrote (reason ``taken_out``) with the title
        the document had, newest first."""
        tenant = _required(tenant_id, "tenant_id")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT t.document_id, d.title, t.deleted_by, t.deleted_at
                    FROM document_tombstones t
                    JOIN documents d ON d.tenant_id = t.tenant_id AND d.id = t.document_id
                    WHERE t.tenant_id = %s AND t.reason = 'taken_out'
                    ORDER BY t.deleted_at DESC, t.id
                    LIMIT %s
                    """,
                    (tenant, int(limit)),
                )
                rows = cur.fetchall()
        return [_as_dict(row) for row in rows]

    def revoke_member_access(self, *, tenant_id: str, principal_id: str) -> list[str]:
        """Take back *principal_id*'s ACL rows on the tenant's documents it
        does not own (Spaces S2-12: a member who leaves a shared space, or is
        removed). Its own documents stay its own. One statement; returns the
        documents whose row went."""
        tenant = _required(tenant_id, "tenant_id")
        principal = _required(principal_id, "principal_id")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM document_acl
                    WHERE tenant_id = %s AND principal_id = %s
                      AND document_id IN (
                          SELECT id FROM documents WHERE tenant_id = %s AND owner_id <> %s
                      )
                    RETURNING document_id
                    """,
                    (tenant, principal, tenant, principal),
                )
                rows = cur.fetchall()
            conn.commit()
        return [str(_as_dict(row)["document_id"]) for row in rows]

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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT * FROM document_blobs
                    WHERE tenant_id = %s AND sha256 = %s AND storage_kind = %s
                    """,
                    (tenant, digest, storage_kind),
                )
                existing = cur.fetchone()
                if existing is not None:
                    if int(_as_dict(existing)["byte_size"]) != size:
                        raise ValueError("existing blob metadata has a conflicting byte size")
                    conn.commit()
                    return _blob(existing)
                cur.execute(
                    """
                    INSERT INTO document_blobs
                        (id, tenant_id, sha256, byte_size, storage_kind, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (str(identifier), tenant, digest, size, storage_kind, _now()),
                )
                cur.execute(
                    "SELECT * FROM document_blobs WHERE tenant_id = %s AND id = %s",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
            conn.commit()
        return _blob(row)

    def get_blob(self, *, tenant_id: str, blob_id: BlobId) -> BlobRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = BlobId(blob_id)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM document_blobs WHERE tenant_id = %s AND id = %s",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
            conn.commit()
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
        with self._pool.connection() as conn:
            try:
                with conn.cursor() as cur:
                    self._require_access(cur, tenant, doc_id, actor, "write")
                    cur.execute(
                        "SELECT * FROM document_blobs WHERE tenant_id = %s AND id = %s",
                        (tenant, str(blob_id)),
                    )
                    blob_row = cur.fetchone()
                    if blob_row is None or _as_dict(blob_row)["sha256"] != digest:
                        raise ValueError(
                            "source blob is unavailable or its checksum does not match"
                        )
                    cur.execute(
                        """
                        SELECT * FROM document_versions
                        WHERE tenant_id = %s AND document_id = %s AND source_sha256 = %s
                        """,
                        (tenant, str(doc_id), digest),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        conn.commit()
                        return _version(existing)
                    self._require_blob_quota(cur, tenant, blob_id)
                    cur.execute(
                        """
                        SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version
                        FROM document_versions
                        WHERE tenant_id = %s AND document_id = %s
                        """,
                        (tenant, str(doc_id)),
                    )
                    number = int(_as_dict(cur.fetchone())["next_version"])
                    now = _now()
                    cur.execute(
                        """
                        INSERT INTO document_versions
                            (id, tenant_id, document_id, version_number, source_blob_id,
                             source_sha256, original_filename, mime_type, metadata_json, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    cur.execute(
                        """
                        UPDATE documents SET current_version_id = %s, updated_at = %s
                        WHERE tenant_id = %s AND id = %s
                        """,
                        (str(identifier), now, tenant, str(doc_id)),
                    )
                    cur.execute(
                        "SELECT * FROM document_versions WHERE tenant_id = %s AND id = %s",
                        (tenant, str(identifier)),
                    )
                    row = cur.fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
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
        """Postgres twin of ``DocumentRepository.discard_unpublished_intake``."""
        tenant = _required(tenant_id, "tenant_id")
        token = _required(intake_token, "intake_token")
        removed = {"version": False, "document": False}
        with self._pool.connection() as conn:
            try:
                with conn.cursor() as cur:
                    if version_id:
                        cur.execute(
                            "SELECT document_id, metadata_json FROM document_versions "
                            "WHERE tenant_id = %s AND id = %s FOR UPDATE",
                            (tenant, str(version_id)),
                        )
                        row = cur.fetchone()
                        row = _as_dict(row) if row is not None else None
                        if row is not None and _decode_json(row["metadata_json"]).get("intake_token") == token:
                            cur.execute(
                                "DELETE FROM document_versions WHERE tenant_id = %s AND id = %s",
                                (tenant, str(version_id)),
                            )
                            cur.execute(
                                """SELECT id FROM document_versions WHERE tenant_id = %s AND document_id = %s
                                ORDER BY version_number DESC LIMIT 1""",
                                (tenant, row["document_id"]),
                            )
                            newest = cur.fetchone()
                            cur.execute(
                                "UPDATE documents SET current_version_id = %s, updated_at = %s "
                                "WHERE tenant_id = %s AND id = %s",
                                (_as_dict(newest)["id"] if newest is not None else None, _now(), tenant,
                                 row["document_id"]),
                            )
                            removed["version"] = True
                    if created_document and document_id:
                        cur.execute(
                            "SELECT metadata_json FROM documents WHERE tenant_id = %s AND id = %s FOR UPDATE",
                            (tenant, str(document_id)),
                        )
                        doc = cur.fetchone()
                        cur.execute(
                            "SELECT COUNT(*) AS n FROM document_versions WHERE tenant_id = %s AND document_id = %s",
                            (tenant, str(document_id)),
                        )
                        remaining = int(_as_dict(cur.fetchone())["n"])
                        if (
                            doc is not None
                            and _decode_json(_as_dict(doc)["metadata_json"]).get("intake_token") == token
                            and remaining == 0
                        ):
                            cur.execute(
                                "DELETE FROM document_acl WHERE tenant_id = %s AND document_id = %s",
                                (tenant, str(document_id)),
                            )
                            cur.execute(
                                "DELETE FROM documents WHERE tenant_id = %s AND id = %s",
                                (tenant, str(document_id)),
                            )
                            removed["document"] = True
                conn.commit()
            except BaseException:
                conn.rollback()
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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM document_versions WHERE tenant_id = %s AND id = %s",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
                if row is not None and actor_id is not None:
                    self._require_access(
                        cur,
                        tenant,
                        DocumentId(_as_dict(row)["document_id"]),
                        actor_id,
                        "read",
                    )
            conn.commit()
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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                if actor_id is not None:
                    self._require_access(cur, tenant, identifier, actor_id, "read")
                cur.execute(
                    """
                    SELECT * FROM document_versions
                    WHERE tenant_id = %s AND document_id = %s
                    ORDER BY version_number
                    """,
                    (tenant, str(identifier)),
                )
                rows = cur.fetchall()
            conn.commit()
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
        """Postgres twin of ``DocumentRepository.record_indexed_version``:
        serialized with an unindex's mark of the document
        (:func:`_lock_document_index`, or a savepoint of this thread's hold
        of it), *still_published* asked inside it, *publication* and
        *index_sequence* recorded with every row."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        version = VersionId(version_id)
        if not chunks:
            raise ValueError("at least one chunk is required")
        if still_published is not None and self._held_cursor(tenant, document) is None:
            raise DocumentNotHeld("a publication's record is written only inside the document's hold")
        now = _now()
        with self._document_transaction(tenant, document) as cur:
            cur.execute(
                """SELECT source_sha256 FROM document_versions
                   WHERE tenant_id = %s AND document_id = %s AND id = %s""",
                (tenant, str(document), str(version)),
            )
            version_row = cur.fetchone()
            if version_row is None:
                raise DocumentAccessError(
                    "document version is unavailable in this tenant"
                )
            src_sha = _as_dict(version_row)["source_sha256"]
            if still_published is not None:
                require_still_published(still_published, chunks)
            cur.execute(
                """UPDATE document_chunks SET active = FALSE, updated_at = %s
                   WHERE tenant_id = %s AND library_id = %s AND document_id = %s""",
                (now, tenant, library, str(document)),
            )
            cur.execute(
                """DELETE FROM document_chunks
                   WHERE tenant_id = %s AND library_id = %s AND version_id = %s""",
                (tenant, library, str(version)),
            )
            for item in chunks:
                if (
                    str(item.document_id) != str(document)
                    or str(item.version_id) != str(version)
                    or item.source_sha256 != src_sha
                ):
                    raise ValueError(
                        "chunk provenance does not match the stored version"
                    )
                provenance = {
                    "parser": item.parser,
                    "parser_version": item.parser_version,
                }
                cur.execute(
                    """INSERT INTO document_chunks
                       (id, tenant_id, library_id, document_id, version_id,
                        source_url, source_sha256, chunk_index, chunk_hash,
                        page_start, page_end, block_ids_json, block_hashes_json,
                        coordinates_json, provenance_json, metadata_json,
                        index_status, active, created_at, updated_at, publication, index_sequence)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                               'indexed', TRUE, %s, %s, %s, %s)""",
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
        clauses = ["tenant_id = %s", "library_id = %s", "document_id = %s"]
        params: list[Any] = [tenant, library, str(document)]
        if version_id is not None:
            clauses.append("version_id = %s")
            params.append(str(VersionId(version_id)))
        if not include_inactive:
            clauses.extend(["active = TRUE", "index_status = 'indexed'"])
        sql = f"""SELECT * FROM document_chunks
                  WHERE {' AND '.join(clauses)}
                  ORDER BY version_id, chunk_index"""
        held = self._held_cursor(tenant, document)
        if held is not None:  # inside this thread's hold: what it wrote so far too
            held[1].execute(sql, params)
            return [_chunk(row) for row in held[1].fetchall()]
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
            conn.commit()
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
        """Postgres twin of ``DocumentRepository.tombstone_document_chunks``:
        with *still_searchable* the document's records are locked
        (:func:`_lock_document_index`, or a savepoint of this thread's hold
        of it, then the rows ``FOR UPDATE``), the library asked and the rows
        it does not hold marked -- with the withdrawal's *index_sequence* --
        in one transaction, so a publication's record written meanwhile waits."""
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        if still_searchable is not None:
            library = _required(library_id or "", "library_id")
            if self._held_cursor(tenant, document) is None:
                raise DocumentNotHeld("an unindex's mark is written only inside the document's hold")
            # One transaction: committed at the block's end, rolled back by
            # any failure -- a reader that fails marks nothing.
            with self._document_transaction(tenant, document) as cur:
                cur.execute(
                    """SELECT id FROM document_chunks
                       WHERE tenant_id = %s AND library_id = %s AND document_id = %s
                         AND index_status != 'tombstoned'
                       FOR UPDATE""",
                    (tenant, library, str(document)),
                )
                rows = [str(_as_dict(row)["id"]) for row in cur.fetchall()]
                kept = set(still_searchable(rows)) if rows else set()
                marked = [row for row in rows if row not in kept]
                count = 0
                if marked:
                    cur.execute(
                        """UPDATE document_chunks
                           SET active = FALSE, index_status = 'tombstoned', updated_at = %s,
                               index_sequence = CASE WHEN %s > 0 THEN %s ELSE index_sequence END
                           WHERE tenant_id = %s AND library_id = %s AND document_id = %s
                             AND id = ANY(%s) AND index_status != 'tombstoned'""",
                        (_now(), int(index_sequence), int(index_sequence), tenant, library, str(document),
                         marked),
                    )
                    count = cur.rowcount
            return int(count or 0)
        library_clause = ""
        params: list[Any] = [_now(), tenant, str(document)]
        if library_id is not None:
            library_clause = " AND library_id = %s"
            params.append(_required(library_id, "library_id"))
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""UPDATE document_chunks
                       SET active = FALSE, index_status = 'tombstoned', updated_at = %s
                       WHERE tenant_id = %s AND document_id = %s
                         AND index_status != 'tombstoned'{library_clause}""",
                    params,
                )
                count = cur.rowcount
            conn.commit()
        return int(count or 0)

    def while_index_record_held(self, *, tenant_id: str, library_id: str, document_id: DocumentId,
                                act: Callable[[IndexRecord], Any]) -> Any:
        """Postgres twin of ``DocumentRepository.while_index_record_held``:
        *act* is called with what is recorded as searchable for the document
        in the library (``IndexRecord``) inside the document's hold
        (:meth:`holding_document_index`, joined when this thread holds it).
        Writes nothing here."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        with self.holding_document_index(tenant_id=tenant, document_id=document):
            cur = self._held_cursor(tenant, document)[1]
            cur.execute(
                """SELECT version_id, id, publication, index_sequence FROM document_chunks
                   WHERE tenant_id = %s AND library_id = %s AND document_id = %s
                     AND active = TRUE AND index_status = 'indexed'""",
                (tenant, library, str(document)),
            )
            rows = [_as_dict(row) for row in cur.fetchall()]
            recorded = IndexRecord.of_rows(
                (r["version_id"], r["id"], r["publication"], r["index_sequence"]) for r in rows)
            return act(recorded)

    def withdrawn_index_sequence(self, *, tenant_id: str, library_id: str, document_id: DocumentId) -> int:
        """Postgres twin of ``DocumentRepository.withdrawn_index_sequence``."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        document = DocumentId(document_id)
        sql = """SELECT COALESCE(MAX(index_sequence), 0) AS top FROM document_chunks
                 WHERE tenant_id = %s AND library_id = %s AND document_id = %s
                   AND index_status = 'tombstoned'"""
        held = self._held_cursor(tenant, document)
        if held is not None:
            held[1].execute(sql, (tenant, library, str(document)))
            return int(_cell(held[1].fetchone(), "top", 0) or 0)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (tenant, library, str(document)))
                row = cur.fetchone()
            conn.commit()
        return int(_cell(row, "top", 0) or 0)

    @install_statements("what is searchable in every space, listed")
    def active_index_entries(self) -> list[tuple[str, str, str, str]]:
        """Every ``(tenant, library, document, version)`` this store records
        as searchable: what the knowledge index must hold."""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT DISTINCT tenant_id, library_id, document_id, version_id
                       FROM document_chunks WHERE active = TRUE AND index_status = 'indexed'
                       ORDER BY tenant_id, library_id, document_id"""
                )
                rows = [_as_dict(row) for row in cur.fetchall()]
            conn.commit()
        return [(str(r["tenant_id"]), str(r["library_id"]), str(r["document_id"]), str(r["version_id"]))
                for r in rows]

    @install_statements("what is searchable in every space, by chunk")
    def active_index_chunk_ids(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """Postgres twin of ``DocumentRepository.active_index_chunk_ids``."""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT tenant_id, library_id, document_id, version_id, id
                       FROM document_chunks WHERE active = TRUE AND index_status = 'indexed'"""
                )
                rows = [_as_dict(row) for row in cur.fetchall()]
            conn.commit()
        return _chunk_ids_by_entry(
            (r["tenant_id"], r["library_id"], r["document_id"], r["version_id"], r["id"]) for r in rows)

    @install_statements("what is searchable in every space, by publication")
    def active_index_publications(self) -> dict[tuple[str, str, str, str], frozenset[str]]:
        """Postgres twin of ``DocumentRepository.active_index_publications``."""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT tenant_id, library_id, document_id, version_id, publication
                       FROM document_chunks WHERE active = TRUE AND index_status = 'indexed'"""
                )
                rows = [_as_dict(row) for row in cur.fetchall()]
            conn.commit()
        return _chunk_ids_by_entry(
            (r["tenant_id"], r["library_id"], r["document_id"], r["version_id"], r["publication"]) for r in rows)

    def indexed_document_ids(self, *, tenant_id: str, library_id: str) -> tuple[str, ...]:
        """Postgres twin of ``DocumentRepository.indexed_document_ids``."""
        tenant = _required(tenant_id, "tenant_id")
        library = _required(library_id, "library_id")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT DISTINCT document_id FROM document_chunks
                       WHERE tenant_id = %s AND library_id = %s AND active = TRUE AND index_status = 'indexed'
                       ORDER BY document_id""",
                    (tenant, library),
                )
                rows = [_as_dict(row) for row in cur.fetchall()]
            conn.commit()
        return tuple(str(r["document_id"]) for r in rows)

    def list_indexed_libraries(
        self, *, tenant_id: str, document_id: DocumentId
    ) -> tuple[str, ...]:
        tenant = _required(tenant_id, "tenant_id")
        document = DocumentId(document_id)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT DISTINCT library_id FROM document_chunks
                       WHERE tenant_id = %s AND document_id = %s
                         AND active = TRUE AND index_status = 'indexed'
                       ORDER BY library_id""",
                    (tenant, str(document)),
                )
                rows = cur.fetchall()
            conn.commit()
        return tuple(_as_dict(row)["library_id"] for row in rows)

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
        with self._pool.connection() as conn:
            try:
                with conn.cursor() as cur:
                    self._require_access(cur, tenant, doc_id, actor, "write")
                    cur.execute(
                        """
                        SELECT 1 FROM document_versions
                        WHERE tenant_id = %s AND id = %s AND document_id = %s
                        """,
                        (tenant, str(ver_id), str(doc_id)),
                    )
                    version_row = cur.fetchone()
                    cur.execute(
                        "SELECT 1 FROM document_blobs WHERE tenant_id = %s AND id = %s",
                        (tenant, str(blob_identifier)),
                    )
                    blob_row = cur.fetchone()
                    if version_row is None or blob_row is None:
                        raise ValueError("version or blob is unavailable in this tenant")
                    cur.execute(
                        """
                        SELECT * FROM document_artifacts
                        WHERE tenant_id = %s AND version_id = %s
                          AND artifact_type = %s AND blob_id = %s
                        """,
                        (tenant, str(ver_id), kind, str(blob_identifier)),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        conn.commit()
                        return _artifact(existing)
                    self._require_blob_quota(cur, tenant, blob_identifier)
                    cur.execute(
                        """
                        INSERT INTO document_artifacts
                            (id, tenant_id, document_id, version_id, blob_id,
                             artifact_type, metadata_json, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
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
                    cur.execute(
                        "SELECT * FROM document_artifacts WHERE tenant_id = %s AND id = %s",
                        (tenant, str(identifier)),
                    )
                    row = cur.fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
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
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM document_artifacts WHERE tenant_id = %s AND id = %s",
                    (tenant, str(identifier)),
                )
                row = cur.fetchone()
                if row is not None and actor_id is not None:
                    self._require_access(
                        cur,
                        tenant,
                        DocumentId(_as_dict(row)["document_id"]),
                        actor_id,
                        "read",
                    )
            conn.commit()
        return _artifact(row) if row is not None else None

    def list_artifacts(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId,
        version_id: VersionId | None = None,
    ) -> list[ArtifactRecord]:
        tenant = _required(tenant_id, "tenant_id")
        identifier = DocumentId(document_id)
        clauses = ["tenant_id = %s", "document_id = %s"]
        params: list[Any] = [tenant, str(identifier)]
        if version_id is not None:
            clauses.append("version_id = %s")
            params.append(str(VersionId(version_id)))
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT * FROM document_artifacts
                    WHERE {' AND '.join(clauses)}
                    ORDER BY created_at DESC, id DESC
                    """,
                    params,
                )
                rows = cur.fetchall()
            conn.commit()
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
        # Its own transaction, or a savepoint of the document's hold: a
        # delete holds it from reading the libraries to here
        # (``DocumentService.delete_document``), and another connection of
        # this thread would wait on the hold's own row locks.
        with self._document_transaction(tenant, identifier, lock=False) as cur:
            # Write access (owner or write ACL) — same as SQLite path.
            self._require_access(cur, tenant, identifier, actor, "write")
            cur.execute(
                """
                UPDATE documents SET deleted_at = %s, updated_at = %s
                WHERE tenant_id = %s AND id = %s AND deleted_at IS NULL
                """,
                (now, now, tenant, str(identifier)),
            )
            cur.execute(
                """
                INSERT INTO document_tombstones
                    (id, tenant_id, document_id, deleted_by, reason, deleted_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, document_id) DO NOTHING
                """,
                (
                    tombstone_id,
                    tenant,
                    str(identifier),
                    actor,
                    normalized_reason,
                    now,
                ),
            )
            cur.execute(
                """UPDATE document_chunks
                   SET active = FALSE, index_status = 'tombstoned', updated_at = %s
                   WHERE tenant_id = %s AND document_id = %s""",
                (now, tenant, str(identifier)),
            )
            cur.execute(
                """
                SELECT * FROM document_tombstones
                WHERE tenant_id = %s AND document_id = %s
                """,
                (tenant, str(identifier)),
            )
            row = cur.fetchone()
        r = _as_dict(row)
        return TombstoneRecord(
            id=r["id"],
            tenant_id=r["tenant_id"],
            document_id=DocumentId(r["document_id"]),
            deleted_by=r["deleted_by"],
            reason=r["reason"],
            deleted_at=str(r["deleted_at"]),
        )

    def _require_blob_quota(self, cur: Any, tenant: str, blob_id: BlobId) -> None:
        """The SQLite repository's quota rule, inside the publishing transaction.

        Postgres stored the tenant quota and never applied it (2026-10-13,
        F08): a tenant could publish past its bytes on Postgres metadata. A
        transaction-scoped advisory lock per tenant serializes the check with
        the insert that follows, so two publishers cannot both pass it.
        """
        cur.execute(
            "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0::bigint))",
            (f"kazma-document-quota:{tenant}",),
        )
        cur.execute(
            "SELECT sha256, storage_kind, byte_size FROM document_blobs WHERE tenant_id = %s AND id = %s",
            (tenant, str(blob_id)),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError("blob is unavailable in this tenant")
        blob = _as_dict(row)
        cur.execute(
            """
            SELECT 1 FROM document_blobs b
            WHERE b.tenant_id = %s AND b.sha256 = %s AND b.storage_kind = %s
              AND b.id IN (
                SELECT source_blob_id FROM document_versions WHERE tenant_id = %s
                UNION
                SELECT blob_id FROM document_artifacts WHERE tenant_id = %s
              )
            LIMIT 1
            """,
            (tenant, blob["sha256"], blob["storage_kind"], tenant, tenant),
        )
        if cur.fetchone() is not None:
            return  # the same bytes are already counted once
        cur.execute(
            """
            SELECT COALESCE(SUM(byte_size), 0) AS total
            FROM (
                SELECT b.sha256, b.storage_kind, MAX(b.byte_size) AS byte_size
                FROM document_blobs b
                JOIN (
                    SELECT source_blob_id AS blob_id FROM document_versions WHERE tenant_id = %s
                    UNION
                    SELECT blob_id FROM document_artifacts WHERE tenant_id = %s
                ) refs ON refs.blob_id = b.id
                WHERE b.tenant_id = %s
                GROUP BY b.sha256, b.storage_kind
            ) t
            """,
            (tenant, tenant, tenant),
        )
        prospective = int(_as_dict(cur.fetchone()).get("total") or 0) + int(blob["byte_size"])
        quota = _space_quota(tenant, self._tenant_quota_bytes)
        if prospective > quota:
            raise ValueError(
                f"tenant blob quota exceeded: {prospective} > {quota}"
            )

    def tenant_referenced_blob_bytes(self, *, tenant_id: str) -> int:
        tenant = _required(tenant_id, "tenant_id")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(byte_size), 0) AS total
                    FROM (
                        SELECT b.sha256, b.storage_kind, MAX(b.byte_size) AS byte_size
                        FROM document_blobs b
                        JOIN (
                            SELECT source_blob_id AS blob_id
                            FROM document_versions WHERE tenant_id = %s
                            UNION
                            SELECT blob_id
                            FROM document_artifacts WHERE tenant_id = %s
                        ) refs ON refs.blob_id = b.id
                        WHERE b.tenant_id = %s
                        GROUP BY b.sha256, b.storage_kind
                    ) t
                    """,
                    (tenant, tenant, tenant),
                )
                row = cur.fetchone()
            conn.commit()
        return int(_as_dict(row).get("total") or 0)

    def tenant_references_sha256(
        self,
        *,
        tenant_id: str,
        sha256: str,
        storage_kind: str | None = None,
    ) -> bool:
        tenant = _required(tenant_id, "tenant_id")
        digest = _sha256(sha256)
        if storage_kind is not None and storage_kind not in _BLOB_KINDS:
            raise ValueError(f"invalid storage kind: {storage_kind!r}")
        # Branch instead of ``(%s IS NULL OR col = %s)`` — Postgres/psycopg3
        # cannot infer the type of an untyped NULL bind (IndeterminateDatatype).
        kind_clause = ""
        params: list[Any] = [tenant, digest]
        if storage_kind is not None:
            kind_clause = " AND b.storage_kind = %s"
            params.append(storage_kind)
        params.extend([tenant, tenant])
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT 1
                    FROM document_blobs b
                    WHERE b.tenant_id = %s AND b.sha256 = %s
                      {kind_clause}
                      AND b.id IN (
                        SELECT source_blob_id FROM document_versions WHERE tenant_id = %s
                        UNION
                        SELECT blob_id FROM document_artifacts WHERE tenant_id = %s
                      )
                    LIMIT 1
                    """,
                    params,
                )
                row = cur.fetchone()
            conn.commit()
        return row is not None

    def _jobs_table_exists(self, cur: Any) -> bool:
        try:
            cur.execute("SELECT to_regclass('public.document_jobs') AS present")
            row = cur.fetchone()
            return bool(row and _cell(row, "present", 0))
        except Exception:
            return False

    def gc_mark(
        self,
        *,
        tombstone_cutoff: str,
        rejected_cutoff: str,
        dead_cutoff: str,
    ) -> dict[str, Any]:
        """Authoritative live reference sets (Postgres metadata)."""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                has_jobs = self._jobs_table_exists(cur)
                if has_jobs:
                    cur.execute(
                        """
                        SELECT DISTINCT v.tenant_id AS tenant_id, v.source_sha256 AS source_sha256
                        FROM document_versions v
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE (d.deleted_at IS NULL OR d.deleted_at >= %s::timestamptz)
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
                                  OR (j.state = 'rejected' AND j.updated_at >= %s::timestamptz)
                                  OR (j.state = 'dead_letter' AND j.updated_at >= %s::timestamptz)
                                )
                            )
                          )
                        """,
                        (tombstone_cutoff, rejected_cutoff, dead_cutoff),
                    )
                else:
                    cur.execute(
                        """
                        SELECT DISTINCT v.tenant_id AS tenant_id, v.source_sha256 AS source_sha256
                        FROM document_versions v
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE (d.deleted_at IS NULL OR d.deleted_at >= %s::timestamptz)
                        """,
                        (tombstone_cutoff,),
                    )
                sources = [(_cell(r, "tenant_id", 0), _cell(r, "source_sha256", 1))
                           for r in cur.fetchall() if r]
                cur.execute(
                    """
                    SELECT DISTINCT a.tenant_id AS tenant_id, b.sha256 AS sha256
                    FROM document_artifacts a
                    JOIN document_blobs b
                      ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                    JOIN documents d
                      ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= %s::timestamptz)
                    """,
                    (tombstone_cutoff,),
                )
                artifacts = [(_cell(r, "tenant_id", 0), _cell(r, "sha256", 1)) for r in cur.fetchall() if r]
                cur.execute(
                    """
                    SELECT v.tenant_id AS tenant_id, v.id AS id, v.document_id AS document_id
                    FROM document_versions v
                    JOIN documents d
                      ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= %s::timestamptz)
                    """,
                    (tombstone_cutoff,),
                )
                versions = [(_cell(r, "tenant_id", 0), _cell(r, "document_id", 2), _cell(r, "id", 1))
                            for r in cur.fetchall() if r]
                cur.execute(
                    """
                    SELECT source_blob_id AS blob_id FROM document_versions
                    UNION
                    SELECT blob_id AS blob_id FROM document_artifacts
                    """
                )
                referenced_blob_ids = {_cell(r, "blob_id", 0) for r in cur.fetchall()
                                       if r and _cell(r, "blob_id", 0)}
        return gc_marks_from_rows(sources, artifacts, versions, referenced_blob_ids)

    def gc_is_live_reference(
        self, *, kind: str, sha: str, tenant_ids: Iterable[str] | None = None,
    ) -> bool:
        """A live row still names *sha* -- of one of *tenant_ids* when given
        (the tenants whose space folder holds the file), else of any."""
        tenants = None if tenant_ids is None else sorted({str(t) for t in tenant_ids})
        if tenants is not None and not tenants:
            return False
        only = "" if tenants is None else " AND b.tenant_id = ANY(%s)"
        params: tuple[Any, ...] = (sha,) if tenants is None else (sha, tenants)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                if kind == "artifacts":
                    cur.execute(
                        """
                        SELECT 1
                        FROM document_artifacts a
                        JOIN document_blobs b
                          ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                        JOIN documents d
                          ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                        WHERE b.sha256 = %s AND b.storage_kind = 'artifacts'
                          AND d.deleted_at IS NULL""" + only + """
                        LIMIT 1
                        """,
                        params,
                    )
                    return cur.fetchone() is not None
                if kind == "originals":
                    cur.execute(
                        """
                        SELECT 1
                        FROM document_versions v
                        JOIN document_blobs b
                          ON b.id = v.source_blob_id AND b.tenant_id = v.tenant_id
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE b.sha256 = %s AND d.deleted_at IS NULL""" + only + """
                        LIMIT 1
                        """,
                        params,
                    )
                    return cur.fetchone() is not None
        return False

    def gc_old_unreferenced_blob_ids(
        self, *, cutoff_iso: str, referenced: set[Any], limit: int
    ) -> list[str]:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id FROM document_blobs
                    WHERE created_at < %s::timestamptz
                    ORDER BY created_at ASC
                    """,
                    (cutoff_iso,),
                )
                rows = cur.fetchall()
        out: list[str] = []
        for r in rows:
            bid = _cell(r, "id", 0)
            if bid not in referenced:
                out.append(bid)
            if len(out) >= max(0, int(limit)):
                break
        return out

    def gc_delete_blob_ids(self, ids: list[str]) -> int:
        if not ids:
            return 0
        deleted = 0
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                for blob_id in ids:
                    try:
                        cur.execute("DELETE FROM document_blobs WHERE id = %s", (blob_id,))
                        deleted += int(cur.rowcount or 0)
                    except Exception:
                        logger.debug("[documents.repository_pg] blob row delete failed", exc_info=True)
            conn.commit()
        return deleted


def document_metadata_backend_name() -> str:
    from .jobs_pg import document_metadata_backend

    return document_metadata_backend()


def resolve_document_repository(
    sqlite_repo: Any,
    *,
    tenant_quota_bytes: int | None = None,
) -> Any:
    """Return Postgres metadata repo when configured, else *sqlite_repo*."""

    if document_metadata_backend_name() != "postgres":
        return sqlite_repo
    from kazma_core.db.pg_helpers import get_pool, no_other_store_on_refusal

    try:
        quota = tenant_quota_bytes
        if quota is None:
            from .config import get_document_config

            quota = get_document_config().quota_tenant_bytes
        pool = get_pool()
        repo = PostgresDocumentRepository(pool, tenant_quota_bytes=int(quota))
        logger.info("[documents.metadata] using Postgres multi-replica metadata repository")
        return repo
    except Exception as exc:  # noqa: BLE001
        no_other_store_on_refusal(exc, "[documents.metadata]")
        logger.warning(
            "[documents.metadata] Postgres metadata repo unavailable (%s); "
            "falling back to SQLite",
            exc,
        )
        return sqlite_repo


def _space_quota(tenant_id: str, install_value: int) -> int:
    """A tenant's documents quota: its space's own limit once Spaces is
    enforced (Spaces S2-08, ``spaces.space_limits``), else the install's one
    value for every tenant (``documents.quotas.tenant_bytes``), as before."""
    from kazma_core.spaces.space_limits import documents_bytes

    return documents_bytes(tenant_id, install_value)
