"""Consistent native backup of the document store (DB + content tree).

Phase 9 backup. The document store is a SQLite metadata DB (``documents.db``)
plus an immutable content-addressed tree (``quarantine/`` / ``originals/`` /
``artifacts/`` / ``manifests/``). A naive copy risks a **torn snapshot** where
the DB references a blob the copy missed.

Consistency strategy (no publication quiesce required):

1. Snapshot ``documents.db`` first via ``sqlite3.backup()`` (holds a read
   lock → a consistent point-in-time). Blob *files* are always written before
   their DB *rows* (``put_stream`` → ``register_blob``), so every blob the
   snapshot references already exists on disk at snapshot time.
2. Copy the referenced content **after** the DB snapshot. Referenced blobs are
   immutable and GC never removes a referenced blob, so each is still present.
   The copy is a superset (extra newer blobs are harmless).
3. **Verify**: re-open the snapshot DB, enumerate every referenced
   ``(sha256, storage_kind)`` and manifest ``(document, version)``, and confirm
   each is present in the backup with a matching checksum. The report lists any
   missing item truthfully (there should be none).

Backups land in :func:`kazma_core.paths.backups_dir` under a timestamped
``document-store-<ts>/`` directory with a ``manifest.json`` of file counts +
checksums.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from kazma_core.atomic_files import atomic_write_text

logger = logging.getLogger(__name__)

__all__ = [
    "copy_object",
    "damaged_entries",
    "installed_document_backends",
    "is_recorded_digest",
    "perform_document_backup",
    "promoted_versions_from_postgres",
    "prune_backups",
    "verify_document_backup",
]

#: ``(tenant, document, version)`` -> the SHA-256 its ready job recorded of
#: the published manifest's bytes ('' for a ready job an older build made,
#: not yet recorded): what a backup requires, and holds each manifest to.
ReadyVersions = dict[tuple[str, str, str], str]

_KIND_DIRS = ("quarantine", "originals", "artifacts")
_COPY_CHUNK = 1 << 20


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_COPY_CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _object_damage(path: Path, rel: str, digest: str) -> str | None:
    """Why the stored object at *path* (its place *rel*, the bytes hashing to
    *digest*) is damaged, or None when it is intact.

    The one rule every copy and every verification of the document store
    keeps (both backups and their offline verification, a restore, the
    migration export and import): a content blob is intact only when its
    bytes hash to the digest the catalog holds for it (its content-addressed
    name, ``storage.blob_digest``); a version manifest only when it is whole
    and the version's own (``models.checked_manifest``: a JSON object whose
    IR matches the digest it carries and names the document and version its
    place names). A digest taken of the copy alone certified an original
    already damaged on disk; a manifest without its digest (``{}``, recheck 2
    X5) was kept as a hand-made fixture. Either way retention then removed
    the last good backup.
    """
    from .models import ManifestDamaged, checked_manifest
    from .storage import blob_digest, manifest_identity

    named = blob_digest(rel)
    if named is not None:
        return None if digest == named else "digest_mismatch"
    identity = manifest_identity(rel)
    if identity is None:
        return None
    try:
        checked_manifest(path.read_bytes(), document_id=identity[0], version_id=identity[1])
    except ManifestDamaged as exc:
        return exc.code
    return None


def copy_object(src: Path, dst: Path, rel: str) -> tuple[str, bool]:
    """Copy one stored object into a backup or a bundle and say whether the
    original was intact: ``(digest of the bytes copied, intact)``, by
    :func:`_object_damage`. Hashed as it is copied (one read)."""
    digest = hashlib.sha256()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as reader, dst.open("wb") as writer:
        for block in iter(lambda: reader.read(_COPY_CHUNK), b""):
            digest.update(block)
            writer.write(block)
    shutil.copystat(src, dst)
    actual = digest.hexdigest()
    return actual, _object_damage(dst, rel, actual) is None


def damaged_entries(checksums: dict[str, str]) -> list[str]:
    """Inventory entries whose recorded digest is not the catalog's: a blob
    is named by its digest, so a backup that recorded another one (an older
    build hashed its copy of a damaged original) holds damaged bytes."""
    from .storage import blob_digest

    return [rel for rel, expected in checksums.items()
            if isinstance(rel, str) and (named := blob_digest(rel)) is not None and expected != named]


def held_object_damage(folder: Path, rel: str, expected: str) -> str | None:
    """Why the object a backup holds at *rel* fails, read from the backup
    alone: ``missing``, ``checksum`` (not the bytes it recorded) or the
    stored-object rule's answer (:func:`_object_damage`), so an older backup
    that copied a damaged manifest by its own digest stops verifying too.
    The offline verification of both backends asks this."""
    path = folder / rel
    if not path.is_file():
        return "missing"
    try:
        actual = _sha256_file(path)
    except OSError:
        return "checksum"
    if actual != expected:
        return "checksum"
    return _object_damage(path, rel, actual)


def _blob_rel_path(kind: str, sha: str) -> Path:
    """A blob's path in the root's own tree (where every tenant's is before
    Spaces is enforced, and where its copy stays after)."""
    from .storage import legacy_blob_rel

    return Path(legacy_blob_rel(kind, sha))


def object_places(make: Any, *args: Any) -> tuple[str, ...] | None:
    """Every place an object can be (``storage.blob_rels`` /
    ``storage.manifest_rels``), or None, with a WARNING, for a reference whose
    id names no file (a catalog row an older build wrote badly): it is
    neither copied nor required, by a backup, its verify or an export alike."""
    try:
        return make(*args)
    except ValueError:
        logger.warning("[documents.backup] a document reference has an id that names no file; "
                       "it is left out")
        return None


def _held_rel(root: Path, rels: tuple[str, ...]) -> str:
    """Where a backup holds an object: where the live store keeps it (the
    first of its places that holds it, ``storage.blob_rels``). Before Spaces
    is enforced that is the root for every tenant, so the backup has the
    shape it had before Spaces and an older build verifies it; after, a
    space's files are under its folder (Spaces S1-12)."""
    from .storage import first_present

    return first_present(root, rels)


def installed_document_backends() -> tuple[str, str]:
    """``(metadata, jobs)``: where the document store serves from.

    Each is ``"sqlite"`` or ``"postgres"``. The running service's own
    repositories when there is one (a fallback is what serves), else the
    configured backends -- a CLI process (``kazma migrate``) has no service,
    and judging by the service alone let it treat a Postgres store as an
    empty local one (DOC-A7, 2026-10-13).
    """
    from .ingestion import peek_ingestion_service
    from .jobs_pg import PostgresDocumentJobRepository, document_jobs_backend, document_metadata_backend

    installed = peek_ingestion_service()
    if installed is not None:
        metadata = "sqlite" if getattr(installed.repository, "backend_name", "sqlite") == "sqlite" else "postgres"
        jobs = "postgres" if isinstance(installed.jobs, PostgresDocumentJobRepository) else "sqlite"
        return metadata, jobs
    from kazma_core.db.backend import get_database_url

    if not get_database_url():
        return "sqlite", "sqlite"
    return document_metadata_backend(), document_jobs_backend()


#: The one shape no backup can hold: metadata on Postgres, jobs on SQLite (a
#: fallback). The coordinated backup's snapshot cannot include a SQLite queue.
UNSUPPORTED_SHAPE = (
    "document_backup_backend_unsupported: document metadata is on Postgres but jobs are "
    "on SQLite (a fallback); no backup can hold both at one point. Restore Postgres for "
    "the job queue (or set KAZMA_DOCUMENTS_JOBS_BACKEND to match) and back up again"
)


def promoted_versions_from_postgres(dsn: str) -> set[str]:
    """Version ids whose source left quarantine, read from the Postgres queue.

    For SQLite metadata beside Postgres jobs (DOC-A6): the snapshot decides
    whether a source is needed from ``quarantine`` or ``originals`` by the
    job events, which are not in ``documents.db`` then. Promotions only ever
    accumulate, so reading them after the snapshot is a safe superset.
    """
    import psycopg

    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT j.version_id FROM document_jobs j
               JOIN document_job_events e ON e.job_id = j.id AND e.tenant_id = j.tenant_id
               WHERE e.to_state IN ('ready_to_parse', 'ocr_required')"""
        )
        return {str(row[0]) for row in cur.fetchall()}


def _ready_versions_from_postgres(dsn: str) -> ReadyVersions:
    """Every ready version and the digest its ready job recorded of its
    published manifest (:data:`ReadyVersions`), read from the Postgres queue,
    for a SQLite catalog beside it: a ready version must have its manifest in
    the backup, its bytes the recorded ones, and the queue that says which
    are ready is not in ``documents.db`` then. A promotion proves only that a
    source moved, not that it was parsed. Read after the snapshot (a
    superset: the verification asks only of documents the snapshot holds)."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM document_jobs WHERE state = 'ready'")
        return _one_per_version(cur.fetchall())


def _one_per_version(rows: Any) -> ReadyVersions:
    """:data:`ReadyVersions` of ready job rows (either store's): per version,
    a recorded job before one an older build made, then the newest -- the
    order ``jobs.ready_parse`` reads."""
    ready: ReadyVersions = {}
    ranked = sorted((dict(row) for row in rows), reverse=True,
                    key=lambda row: (bool(row.get("manifest_sha256")), str(row.get("updated_at") or "")))
    for row in ranked:
        key = (str(row["tenant_id"]), str(row["document_id"]), str(row["version_id"]))
        ready.setdefault(key, str(row.get("manifest_sha256") or ""))
    return ready


def _snapshot_ready(conn: sqlite3.Connection) -> ReadyVersions | None:
    """The snapshot's own ready versions, by its own queue, of documents it
    has not deleted; None when the snapshot holds no queue."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='document_jobs'").fetchone():
        return None
    columns = {row[1] for row in conn.execute("PRAGMA table_info(document_jobs)")}
    sha = "j.manifest_sha256" if "manifest_sha256" in columns else "''"
    conn.row_factory = sqlite3.Row
    try:
        return _one_per_version(conn.execute(
            f"""SELECT j.tenant_id, j.document_id, j.version_id, {sha} AS manifest_sha256, j.updated_at
               FROM document_jobs j JOIN documents d
                 ON d.id=j.document_id AND d.tenant_id=j.tenant_id
               WHERE j.state='ready' AND d.deleted_at IS NULL"""  # noqa: S608 - a fixed column or ''
        ))
    finally:
        conn.row_factory = None


def _inventory_rows(ready: ReadyVersions) -> list[list[str]]:
    """The ready inventory as a backup records it: sorted ``[tenant,
    document, version, digest]``."""
    return sorted([t, d, v, sha] for (t, d, v), sha in ready.items())


def _inventory_of(rows: Any) -> ReadyVersions:
    """A recorded ready inventory back (an older build's rows had no digest)."""
    ready: ReadyVersions = {}
    for row in rows:
        tenant, doc, ver, *rest = row
        ready[(str(tenant), str(doc), str(ver))] = str(rest[0]) if rest else ""
    return ready


def is_recorded_digest(value: object) -> bool:
    """Whether *value* is a recorded publication digest (the SHA-256 of a
    published manifest's bytes, ``PublishedParse``): '' -- a ready job an
    older build made, not recorded yet -- or anything else proves nothing."""
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


#: The four fields that bind a backup's ready inventory to its snapshot
#: (recheck 3 and 4, D5). A backup with none of them is an older build's.
INVENTORY_FIELDS = ("jobs_backend", "ready_versions", "ready_count", "queue_inventory_sha256")


def _queue_inventory_digest(stored: dict[str, Any], *, snapshot_entry: str = "documents.db") -> str:
    """The digest that binds a backup's queue inventory to its snapshot
    (recheck 3, D5): over the backend marker, both lists, the count of ready
    versions and the snapshot's own recorded digest (*snapshot_entry*: the
    SQLite snapshot, or a Postgres backup's dump). An inventory emptied, or
    a marker lost, after the backup was written no longer matches it."""
    promoted = stored.get("promoted_versions")
    ready = stored.get("ready_versions")
    body = {
        "jobs_backend": stored.get("jobs_backend"),
        "promoted_versions": sorted(map(str, promoted)) if isinstance(promoted, list) else promoted,
        "ready_versions": _inventory_rows(_inventory_of(ready)) if isinstance(ready, list) else ready,
        "ready_count": stored.get("ready_count"),
        "snapshot_sha256": (stored.get("checksums") or {}).get(snapshot_entry)
        if isinstance(stored.get("checksums"), dict) else None,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _inventory_problems(
    stored: dict[str, Any], *, snapshot_entry: str = "documents.db", backend_required: str | None = None,
) -> list[str]:
    """What is wrong with the queue inventory a backup recorded: the backend
    marker and the ready inventory are required, the Postgres queue's
    promotions too (beside a SQLite catalog), the count must be the
    inventory's and the binding (:func:`_queue_inventory_digest`) must hold.
    Fails closed: a backup an older build wrote, with none of these, does not
    verify. *backend_required*: the one backend a format holds (a Postgres
    backup's queue is in its own dump, with no promotions recorded)."""
    problems: list[str] = []
    backend = stored.get("jobs_backend")
    if backend not in ("sqlite", "postgres") or (backend_required and backend != backend_required):
        problems.append("backend_marker_missing")
    ready = stored.get("ready_versions")
    promotions_needed = backend == "postgres" and backend_required is None
    if not isinstance(ready, list) or (promotions_needed and not isinstance(stored.get("promoted_versions"), list)):
        problems.append("queue_inventory_missing")
    elif stored.get("ready_count") != len(ready):
        problems.append("queue_inventory_mismatch")
    bound = stored.get("queue_inventory_sha256")
    if not isinstance(bound, str):
        problems.append("queue_inventory_missing")
    elif bound != _queue_inventory_digest(stored, snapshot_entry=snapshot_entry):
        problems.append("queue_inventory_mismatch")
    return list(dict.fromkeys(problems))


def _perform_installed_pg_backup(dest_dir: str | Path | None, *, retention: int) -> dict[str, Any]:
    """The installed Postgres store, through the coordinated backup (F06)."""
    from kazma_core.db.backend import get_database_url

    from . import backup_pg
    from .config import get_document_storage_root

    dsn = get_database_url()
    if not dsn:
        return {"ok": False, "error": "document metadata is on Postgres but no database URL is set"}
    if dest_dir is None:
        from kazma_core.paths import backups_dir

        dest_dir = backups_dir()
    report = backup_pg.perform_pg_document_backup(
        dsn=dsn, storage_root=get_document_storage_root(), dest_dir=dest_dir)
    if report.get("path"):
        # After every run that left a folder, verified or not: the failures
        # are bounded too (recheck 4, Z1), and never displace a verified one.
        prune_backups(Path(dest_dir), Path(dest_dir).glob("document-pg-*"), retention=retention,
                      verified=lambda folder: bool(backup_pg.verify_pg_document_backup(folder)["ok"]))
    return report


def perform_document_backup(
    *,
    storage_root: str | Path | None = None,
    dest_dir: str | Path | None = None,
    retention: int = 5,
) -> dict[str, Any]:
    """Back up ``documents.db`` + referenced content to a timestamped dir.

    Returns a report dict (paths, counts, checksums, verification result).
    Best-effort: returns ``{"ok": False, ...}`` on failure rather than raising.
    """
    out: Path | None = None
    try:
        promoted: set[str] | None = None
        ready: ReadyVersions | None = None
        jobs_backend = "sqlite"
        if storage_root is None:
            # The path follows where the CATALOG is (DOC-A6, 2026-10-13): the
            # jobs backend alone sent a SQLite catalog beside a Postgres queue
            # to the coordinated backup, which read a catalog that was not
            # there (or copied stale leftover tables).
            metadata, jobs = installed_document_backends()
            if metadata == "postgres":
                if jobs != "postgres":
                    return {"ok": False, "error": UNSUPPORTED_SHAPE}
                return _perform_installed_pg_backup(dest_dir, retention=retention)
            if jobs == "postgres":
                from kazma_core.db.backend import get_database_url

                from .config import get_document_storage_root

                dsn = get_database_url()
                if not dsn:
                    return {"ok": False, "error": "document jobs are on Postgres but no database URL is set"}
                storage_root = get_document_storage_root()
                jobs_backend = "postgres"
            else:
                from .config import get_document_storage_root

                storage_root = get_document_storage_root()
        root = Path(storage_root)
        db_src = root / "documents.db"
        if not db_src.exists():
            return {"ok": True, "skipped": "no documents.db yet"}

        if dest_dir is None:
            from kazma_core.paths import backups_dir

            dest_dir = backups_dir()
        ts = int(time.time())
        name = f"document-store-{ts}-{uuid.uuid4().hex[:12]}"
        # Written under a partial name and renamed at the end: a failed run
        # leaves no folder that looks like a backup.
        out = Path(dest_dir) / f".{name}.partial"
        out.mkdir(parents=True, exist_ok=False)

        # 1) Consistent DB snapshot FIRST (read lock → point-in-time).
        from kazma_core.memory.backup import backup_one

        db_dest = out / "documents.db"
        if not backup_one(db_src, db_dest):
            shutil.rmtree(out, ignore_errors=True)
            return {"ok": False, "error": "documents.db snapshot failed"}
        if jobs_backend == "postgres":
            # After the snapshot: promotions only accumulate (a superset).
            promoted = promoted_versions_from_postgres(dsn)
            ready = _ready_versions_from_postgres(dsn)
        snapshot = _open_snapshot(db_dest)
        try:
            # Each ready version and the digest its ready job recorded: its
            # manifest is required and must be those bytes (recheck 3).
            own = _snapshot_ready(snapshot)
            required_ready = _ready_in_snapshot(snapshot, ready)
        finally:
            snapshot.close()
        if jobs_backend == "sqlite":
            ready = own or {}

        # 2) Copy content referenced by the snapshot (superset-safe).
        refs, versions = _read_references(db_dest, promoted_versions=promoted)
        checksums: dict[str, str] = {"documents.db": _sha256_file(db_dest)}
        copied = 0
        damaged: list[str] = []
        from .storage import blob_rels, manifest_rels

        for tenant, sha, kind in refs:
            places = object_places(blob_rels, tenant, kind, sha)
            if places is None:
                continue
            rel_key = _held_rel(root, places)
            # The catalog's digest, never the copy's (copy_object).
            checksums[rel_key] = sha
            src = root / rel_key
            if not src.is_file():
                continue
            dst = out / rel_key
            if not dst.exists():
                _digest, intact = copy_object(src, dst, rel_key)
                if not intact:
                    damaged.append(rel_key)
                copied += 1

        manifests_copied = 0
        for tenant, doc_id, ver_id in versions:
            places = object_places(manifest_rels, tenant, doc_id, ver_id)
            if places is None:
                continue
            rel = _held_rel(root, places)
            src = root / rel
            if not src.is_file():
                continue
            checksums[rel], intact = copy_object(src, out / rel, rel)
            recorded = required_ready.get((str(tenant), str(doc_id), str(ver_id)))
            if not intact or (recorded and checksums[rel] != recorded):
                # Whole and self-consistent is not enough: a ready version's
                # manifest is the bytes its ready job recorded.
                damaged.append(rel)
            manifests_copied += 1
        if damaged:
            logger.error("[documents.backup] %d stored document file(s) do not match their digest; "
                         "this backup is not verified and older backups are kept: %s",
                         len(damaged), ", ".join(damaged[:5]))

        # 3) Verify + write manifest.
        inventory: dict[str, Any] = {
            # Where the job queue was: with "postgres" it is not in this
            # snapshot but in the whole-database dump (pg_shared); the
            # promotions it held are kept so the backup verifies later.
            "jobs_backend": jobs_backend,
            "promoted_versions": sorted(promoted) if promoted is not None else None,
            # Every ready version that queue held and the digest its ready job
            # recorded: its manifest is required, and must be those bytes.
            "ready_versions": _inventory_rows(ready or {}),
            "ready_count": len(ready or {}),
            "checksums": checksums,
        }
        # Bound to the snapshot: an emptied inventory or a lost marker no
        # longer verifies (recheck 3, D5).
        inventory["queue_inventory_sha256"] = _queue_inventory_digest(inventory)
        verification = verify_document_backup(
            backup_dir=out, checksums=checksums, promoted_versions=promoted,
            damaged_at_backup=damaged, ready_versions=ready, inventory=inventory,
        )
        manifest = {
            "created_epoch": ts,
            "referenced_blobs": len(refs),
            "copied_blobs": copied,
            "manifests": manifests_copied,
            "verification": verification,
            **inventory,
            # Originals and manifests that did not match their digest when
            # copied: this backup never verifies, so it never displaces one.
            "damaged_at_backup": damaged,
        }
        atomic_write_text(out / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        final = out.with_name(name)
        out.rename(final)
        out = final
        if verification.get("unrecorded"):
            logger.warning(
                "[documents.backup] %d ready version(s) have no record of their published parse (an older "
                "build made them ready and the upgrade has not recorded them yet); this backup cannot prove "
                "it is complete, is not verified, and older backups are kept", len(verification["unrecorded"]))
        # After every run, verified or not: only a verified backup counts,
        # and the ones that are not are bounded (recheck 4, Z1).
        _prune_old(Path(dest_dir), retention=retention)
        logger.info(
            "[documents.backup] backed up documents.db + %d blob(s) → %s (verified=%s)",
            copied,
            out.name,
            verification["ok"],
        )
        return {"ok": bool(verification["ok"]), "path": str(out), **manifest}
    except Exception as exc:  # noqa: BLE001 - backup must never crash the worker
        logger.warning("[documents.backup] backup failed: %s", exc, exc_info=True)
        if out is not None and out.name.endswith(".partial"):
            shutil.rmtree(out, ignore_errors=True)
        return {"ok": False, "error": str(exc)[:200]}


def _open_snapshot(db_path: Path, *, snapshot: bool = True) -> sqlite3.Connection:
    """Open a document-store database to read, leaving its folder as it was.

    A snapshot (a backup's copy, which nothing else opens) is opened
    ``immutable=1`` (audit 2026-10-26 AUD-116): ``sqlite3.backup()`` keeps the
    source's WAL journal mode in the copy's header, and ``mode=ro`` on a WAL
    database creates ``-wal`` and ``-shm`` beside it -- files in a backup
    folder its checksums never named. A live database (*snapshot* False) keeps
    ``mode=ro``: ``immutable`` would ignore its WAL and miss recent rows.
    """
    query = "?mode=ro&immutable=1" if snapshot else "?mode=ro"
    return sqlite3.connect(db_path.resolve().as_uri() + query, uri=True)


def _read_references(
    db_path: Path, *, promoted_versions: set[str] | None = None, snapshot: bool = True,
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """Return blobs ``(tenant, sha, kind)`` and versions ``(tenant, document,
    version)`` still owned by a document that is not deleted. The tenant
    names the space whose folder holds the file (Spaces S1-12).

    A soft-deleted document can keep its version row after garbage collection
    has removed the file. That missing file must not fail a backup or a
    migrate. A blob still referenced by any live document stays required,
    including when a deleted document points at the same bytes.

    ``promoted_versions``: the versions whose source left quarantine, when
    the job queue is elsewhere (Postgres); else the snapshot's own events.
    ``snapshot``: *db_path* is a copy nothing else opens (see
    :func:`_open_snapshot`); False for a live database.
    """
    refs: list[tuple[str, str, str]] = []
    versions: list[tuple[str, str, str]] = []
    conn = _open_snapshot(db_path, snapshot=snapshot)
    try:
        conn.row_factory = sqlite3.Row
        # Inspection must not mutate the snapshot whose bytes were hashed.
        conn.execute("PRAGMA busy_timeout=5000")
        # Promotions are a space's own (tenant, digest): the same bytes
        # validated in one space say nothing of another's copy, which may
        # still be only in quarantine in its own folder.
        promoted: set[tuple[str, str]] = set()
        if promoted_versions is not None:
            promoted = {(row[1], row[2]) for row in conn.execute(
                """SELECT v.id, v.tenant_id, v.source_sha256 FROM document_versions v
                   JOIN documents d ON d.id=v.document_id AND d.tenant_id=v.tenant_id
                   WHERE d.deleted_at IS NULL"""
            ) if str(row[0]) in promoted_versions}
        elif conn.execute("SELECT 1 FROM sqlite_master WHERE name='document_job_events'").fetchone():
            promoted = {(row[0], row[1]) for row in conn.execute(
                """SELECT DISTINCT v.tenant_id, v.source_sha256 FROM document_versions v
                   JOIN documents d ON d.id=v.document_id AND d.tenant_id=v.tenant_id
                   JOIN document_jobs j ON j.version_id=v.id AND j.tenant_id=v.tenant_id
                   JOIN document_job_events e ON e.job_id=j.id AND e.tenant_id=j.tenant_id
                   WHERE d.deleted_at IS NULL AND e.to_state IN ('ready_to_parse','ocr_required')"""
            )}
        for row in conn.execute(
            """
            SELECT DISTINCT b.tenant_id, b.sha256, b.storage_kind, 'source' AS origin
            FROM document_blobs b JOIN document_versions v
              ON v.source_blob_id=b.id AND v.tenant_id=b.tenant_id
            JOIN documents d ON d.id=v.document_id AND d.tenant_id=v.tenant_id
            WHERE d.deleted_at IS NULL
            UNION
            SELECT DISTINCT b.tenant_id, b.sha256, b.storage_kind, 'artifact' AS origin
            FROM document_blobs b JOIN document_artifacts a
              ON a.blob_id=b.id AND a.tenant_id=b.tenant_id
            JOIN documents d ON d.id=a.document_id AND d.tenant_id=a.tenant_id
            WHERE d.deleted_at IS NULL
            """
        ):
            kind = row["storage_kind"]
            # Intake metadata retains its original quarantine provenance.
            # The durable validated event proves that execution now requires
            # originals, while GC may legitimately remove quarantine copies.
            if row["origin"] == "source" and (row["tenant_id"], row["sha256"]) in promoted:
                kind = "originals"
            refs.append((row["tenant_id"], row["sha256"], kind))
        for row in conn.execute(
            """
            SELECT v.tenant_id AS tenant_id, v.id AS id, v.document_id AS document_id
            FROM document_versions v
            JOIN documents d ON d.id = v.document_id
            WHERE d.deleted_at IS NULL
            """
        ):
            versions.append((row["tenant_id"], row["document_id"], row["id"]))
    finally:
        conn.close()
    return sorted(set(refs)), versions


def _live_versions(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    """``(tenant, document, version)`` of every version of a document the
    snapshot has not deleted."""
    return {(str(t), str(d), str(v)) for t, d, v in conn.execute(
        """SELECT v.tenant_id, v.document_id, v.id FROM document_versions v
           JOIN documents d ON d.id=v.document_id AND d.tenant_id=v.tenant_id
           WHERE d.deleted_at IS NULL"""
    )}


def _ready_in_snapshot(conn: sqlite3.Connection, ready_versions: ReadyVersions | None) -> ReadyVersions:
    """Each ready version of a document the snapshot holds and has not
    deleted, and the digest its ready job recorded: its manifest is
    required, and must be those bytes. Read from the snapshot's own queue,
    and from the Postgres queue's ready versions recorded beside a SQLite
    catalog (*ready_versions*): with the queue elsewhere the snapshot has no
    jobs, and a promotion alone let a backup verify with a ready document's
    only manifest gone."""
    ready: ReadyVersions = dict(_snapshot_ready(conn) or {})
    if ready_versions:
        live = _live_versions(conn)
        for key, sha in ready_versions.items():
            if key in live and (key not in ready or (sha and not ready[key])):
                ready[key] = sha
    return ready


def _recorded_inventory(out: Path) -> dict[str, Any]:
    """What a backup recorded in its ``manifest.json``: its checksums, the
    problems of its queue inventory (:func:`_inventory_problems`), the
    queue's backend, the promotions and ready versions it held, and the
    files that did not match their digest when copied. The queue was
    elsewhere, or in the snapshot: which, and what it held, is known only
    from what the backup recorded, bound to its snapshot. Without that the
    snapshot cannot say what is required: unverifiable (recheck 2 and 3,
    D5)."""
    found: dict[str, Any] = {"checksums": {}, "problems": [], "jobs_backend": None,
                             "promoted_versions": None, "ready_versions": None, "damaged_at_backup": []}
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        found["problems"].append("missing_backup_manifest")
        return found
    try:
        stored = json.loads(manifest_path.read_text(encoding="utf-8"))
        found["checksums"] = stored["checksums"]
        found["problems"] += _inventory_problems(stored)
        found["jobs_backend"] = stored.get("jobs_backend")
        if isinstance(stored.get("promoted_versions"), list):
            found["promoted_versions"] = {str(v) for v in stored["promoted_versions"]}
        if isinstance(stored.get("ready_versions"), list):
            found["ready_versions"] = _inventory_of(stored["ready_versions"])
        found["damaged_at_backup"] = [str(rel) for rel in stored.get("damaged_at_backup") or []]
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        found.update(checksums={}, problems=["invalid_backup_manifest"])
    return found


def verify_document_backup(
    *, backup_dir: str | Path, checksums: dict[str, str] | None = None,
    promoted_versions: set[str] | None = None,
    damaged_at_backup: list[str] | None = None,
    ready_versions: ReadyVersions | None = None,
    inventory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify every referenced blob is present in the backup with right checksum.

    If ``checksums`` is not supplied it is read from the backup's
    ``manifest.json``, with the queue inventory it recorded -- its backend,
    the promotions and ready versions a Postgres queue held at backup time
    (``promoted_versions``, ``ready_versions``), bound to the snapshot
    (:func:`_queue_inventory_digest`; recheck 3, D5: fails closed when any is
    missing, or the binding or the snapshot contradicts it) -- and the files
    that did not match their digest when copied (``damaged_at_backup``).
    *inventory*: the one the backup is about to record, checked the same
    way. A blob's recorded checksum must be the digest it is named by (the
    catalog's, :func:`damaged_entries`); a ready version's manifest must be
    the bytes its ready job recorded. Returns ``{"ok": bool, "checked": int,
    "missing": [...], "corrupt": [...], "invalid_inventory": [...]}``.
    """
    out = Path(backup_dir).resolve()
    invalid_inventory: list[str] = []
    jobs_backend: str | None = None
    if inventory is not None:
        invalid_inventory += _inventory_problems(inventory)
        jobs_backend = inventory.get("jobs_backend")
    if checksums is None:
        recorded_here = _recorded_inventory(out)
        checksums = recorded_here["checksums"]
        invalid_inventory += recorded_here["problems"]
        jobs_backend = recorded_here["jobs_backend"]
        if promoted_versions is None:
            promoted_versions = recorded_here["promoted_versions"]
        if ready_versions is None:
            ready_versions = recorded_here["ready_versions"]
        if damaged_at_backup is None:
            damaged_at_backup = recorded_here["damaged_at_backup"]
    if not isinstance(checksums, dict) or not checksums:
        checksums = {}
        invalid_inventory.append("empty_backup_inventory")
    missing: list[str] = []
    corrupt: list[str] = []
    unrecorded: list[str] = []
    if "documents.db" not in checksums:
        invalid_inventory.append("metadata_not_checksummed")
    # Independently derive required objects from the DB snapshot. An omitted
    # inventory entry must not make a referenced object optional.
    db_path = out / "documents.db"
    if db_path.is_file():
        try:
            from .storage import blob_rels, manifest_rels

            refs, _versions = _read_references(db_path, promoted_versions=promoted_versions)
            # A required object may be held at any of its places: the root
            # (a backup taken before Spaces was enforced, or by an older
            # build) or its space's folder (after).
            required = {
                places for tenant, sha, kind in refs
                if (places := object_places(blob_rels, tenant, kind, sha)) is not None
            }
            conn = _open_snapshot(db_path)
            recorded: dict[tuple[str, ...], str] = {}
            try:
                own = _snapshot_ready(conn)
                if jobs_backend == "sqlite" and own is None and _live_versions(conn):
                    # Said to be in the snapshot, and the snapshot holds live
                    # versions and no queue: a lost or wrong marker.
                    invalid_inventory.append("queue_not_in_snapshot")
                elif jobs_backend == "sqlite" and ready_versions is not None and own is not None and (
                        ready_versions != own):
                    invalid_inventory.append("queue_inventory_mismatch")
                for (tenant, doc, ver), sha in _ready_in_snapshot(conn, ready_versions).items():
                    places = object_places(manifest_rels, tenant, doc, ver)
                    if places is not None:
                        required.add(places)
                        if is_recorded_digest(sha):
                            recorded[places] = sha
                        else:
                            # Ready with no record of its published parse (an
                            # older build's job): whatever manifest is held
                            # cannot be proved the published one, so this
                            # backup proves nothing complete and never counts
                            # as verified (recheck 4, Z1).
                            unrecorded.append(f"{doc}/{ver}")
            finally:
                conn.close()
            for candidates in sorted(required):
                rel = next((c for c in candidates if c in checksums), candidates[0])
                if rel not in checksums:
                    invalid_inventory.append("required_object_not_checksummed:" + rel)
                elif candidates in recorded and checksums[rel] != recorded[candidates]:
                    # Held, whole and consistent with itself, but not the
                    # parse its ready job recorded (recheck 3).
                    corrupt.append(rel)
                if not (out / rel).is_file():
                    missing.append(rel)
        except (sqlite3.Error, OSError, ValueError):
            invalid_inventory.append("metadata_snapshot_unreadable")
    else:
        missing.append("documents.db")
    for rel, expected in checksums.items():
        if not isinstance(rel, str) or not isinstance(expected, str) or len(expected) != 64:
            invalid_inventory.append("invalid_checksum_entry")
            continue
        if not (out / rel).resolve().is_relative_to(out):
            invalid_inventory.append("unsafe_inventory_path")
            continue
        damage = held_object_damage(out, rel, expected)
        if damage == "missing":
            missing.append(rel)
        elif damage is not None and rel not in corrupt:
            corrupt.append(rel)
    corrupt += [rel for rel in [*damaged_entries(checksums), *(damaged_at_backup or [])] if rel not in corrupt]
    if unrecorded:
        invalid_inventory.append("unrecorded_publication")
    invalid_inventory = list(dict.fromkeys(invalid_inventory))
    return {
        "ok": not missing and not corrupt and not invalid_inventory,
        "checked": len(checksums),
        "missing": sorted(set(missing))[:50],
        "corrupt": corrupt[:50],
        "invalid_inventory": invalid_inventory[:50],
        "unrecorded": sorted(set(unrecorded))[:50],
    }


#: Failed backups kept beside the verified ones, for the operator to look
#: into: at most this many, the newest, and none older than
#: :data:`FAILED_BACKUP_MAX_AGE_S` (recheck 4: a store whose backups kept
#: failing grew a folder per run, without bound).
FAILED_BACKUPS_KEPT = 2
FAILED_BACKUP_MAX_AGE_S = 14 * 24 * 3600


def _written_verified(folder: Path) -> bool:
    """Whether the build that wrote *folder* verified it (its own
    ``manifest.json`` says ``verification.ok``): an earlier recovery point,
    though the rules of this build no longer prove it complete (an older
    format, recheck 3). Read only to decide how long it is kept."""
    try:
        stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    verification = stored.get("verification") if isinstance(stored, dict) else None
    return isinstance(verification, dict) and verification.get("ok") is True


def prune_backups(
    dest_dir: Path, folders: Iterable[Path], *, retention: int, verified: Callable[[Path], bool],
    now: float | None = None,
) -> int:
    """Remove the backup *folders* of *dest_dir* (one format's) the
    retention no longer keeps; the one rule of both formats (recheck 4, Z1).
    Returns how many were removed.

    * **Verified** (*verified*: under this build's rules, which require each
      ready version's recorded publication): only these count. The newest
      *retention* are always kept; older ones are removed.
    * **Earlier recovery points** (verified by the build that wrote them,
      :func:`_written_verified`, but not under these rules -- an older
      format, or a ready version with no recorded publication): never
      counted, so they never displace a verified backup, and kept until
      *retention* newer verified ones exist; at most *retention* of them.
      Backups that could not prove they were complete once removed the last
      good copies (Z1).
    * **Failed** (never verified): never counted; at most
      :data:`FAILED_BACKUPS_KEPT`, none older than
      :data:`FAILED_BACKUP_MAX_AGE_S`, none older than a full window of
      verified ones.

    A folder whose age cannot be read is left alone.
    """
    parent = dest_dir.resolve()
    moment = time.time() if now is None else now
    ages: dict[Path, float] = {}
    for path in folders:
        try:
            if path.is_dir() and path.resolve().parent == parent:
                ages[path] = path.stat().st_mtime
        except OSError:
            continue

    def newest_first(paths: Any) -> list[Path]:
        return sorted(paths, key=lambda p: ages[p], reverse=True)

    window = max(1, int(retention))
    good = newest_first(p for p in ages if verified(p))
    keep, stale = good[:window], good[window:]
    full_since = min(ages[p] for p in keep) if len(keep) >= window else None
    rest = set(ages) - set(good)
    earlier = newest_first(p for p in rest if _written_verified(p))
    failed = newest_first(rest - set(earlier))
    stale += [p for n, p in enumerate(earlier)
              if n >= window or (full_since is not None and ages[p] < full_since)]
    stale += [p for n, p in enumerate(failed)
              if n >= FAILED_BACKUPS_KEPT or moment - ages[p] > FAILED_BACKUP_MAX_AGE_S
              or (full_since is not None and ages[p] < full_since)]
    deleted = 0
    for folder in stale:
        try:
            shutil.rmtree(folder)
            deleted += 1
        except OSError:
            logger.warning("[documents.backup] could not prune %s", folder.name, exc_info=True)
    return deleted


def _prune_old(dest_dir: Path, *, retention: int) -> int:
    """The SQLite store's backups by :func:`prune_backups`."""
    return prune_backups(dest_dir, dest_dir.glob("document-store-*"), retention=retention,
                         verified=lambda folder: bool(verify_document_backup(backup_dir=folder)["ok"]))
