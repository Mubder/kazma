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
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from kazma_core.atomic_files import atomic_write_text
from kazma_core.workspace.real_paths import checked_child

logger = logging.getLogger(__name__)

__all__ = [
    "authoritative_digests",
    "check_held_files",
    "copy_object",
    "installed_document_backends",
    "newest_ready",
    "perform_document_backup",
    "promoted_versions_from_postgres",
    "prune_backups",
    "read_backup_manifest",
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


def copy_object(src: Path, dst: Path, rel: str, *, keep_damaged: bool = True,
                roots: tuple[Path, Path] | None = None) -> tuple[str, bool]:
    """Copy one stored object into a backup or a bundle and say whether the
    original was intact: ``(digest of the bytes copied, intact)``, by
    :func:`_object_damage`. Hashed as it is copied (one read).

    Whole or not at all (recheck 8, the failure matrix): the bytes are
    written under a temporary name beside *dst* and renamed into place only
    once every one is copied and judged -- a copy cut short never stands at
    *dst*, where an import that skips files already there took it for
    whole. *keep_damaged* False: a copy that is not intact is never put in
    place (a restore, an import). The copy takes the original's times,
    never its permission bits (recheck 8, R8-4): a read-only original made
    a read-only copy, which Windows would not delete -- a damaged optional
    parse could not be left out, the run failed, and its partial folder was
    abandoned. The copy is the backup's own, writable by it; the original
    is never changed.

    What was written is checked, not only what was read (recheck 9): a
    write that took fewer bytes than it was given raises, and the finished
    copy must hold exactly the bytes read -- a stream that answered a short
    count without raising published a truncated original as intact, its
    digest taken of the input."""
    # Store operations always supply both roots. A single-file caller
    # supplies its source directly and the destination's relative name.
    if roots is None:
        source, target = src.parent, dst
        for _ in rel.split("/"):
            target = target.parent
        source_name = src.name
    else:
        source, target = roots
        source_name = rel
    if checked_child(source, source_name) != src or checked_child(target, rel) != dst:
        raise OSError("document copy paths do not match the recorded name")
    digest = hashlib.sha256()
    dst.parent.mkdir(parents=True, exist_ok=True)
    scratch = dst.with_name(f".{dst.name}.{uuid.uuid4().hex[:12]}.copying").relative_to(target).as_posix()
    temp = checked_child(target, scratch)
    owned = False
    try:
        size = 0
        with checked_child(source, source_name).open("rb") as reader, temp.open("xb") as writer:
            owned = True
            for block in iter(lambda: reader.read(_COPY_CHUNK), b""):
                digest.update(block)
                written = writer.write(block)
                if written != len(block):
                    raise OSError(f"a copy wrote {written} of {len(block)} bytes: {rel}")
                size += len(block)
            times = os.fstat(reader.fileno())
        temp = checked_child(target, scratch)
        if temp.stat().st_size != size:
            raise OSError(f"a copy holds {temp.stat().st_size} of the {size} bytes read: {rel}")
        os.utime(temp, ns=(times.st_atime_ns, times.st_mtime_ns))
        actual = digest.hexdigest()
        intact = _object_damage(temp, rel, actual) is None
        if intact or keep_damaged:
            os.replace(checked_child(target, scratch), checked_child(target, rel))
            owned = False
        return actual, intact
    finally:
        if owned:
            try:
                checked_child(target, scratch).unlink(missing_ok=True)
            except OSError:
                logger.warning("[documents.backup] a copy cut short could not be removed: %s", temp.name)


def _damaged_entries(checksums: dict[str, str]) -> list[str]:
    """Inventory entries whose recorded digest is not the catalog's: a blob
    is named by its digest, so a backup that recorded another one (an older
    build hashed its copy of a damaged original) holds damaged bytes."""
    from .storage import blob_digest

    return [rel for rel, expected in checksums.items()
            if isinstance(rel, str) and (named := blob_digest(rel)) is not None and expected != named]


#: What :func:`_held_object_damage` answers for a file that could not be
#: read (a permission refused, a device error): not damage -- the backup's
#: standing is unknown until it can be read (recheck 5, A1).
UNREADABLE = "unreadable"


def _held_object_damage(folder: Path, rel: str, expected: str) -> str | None:
    """Why the object a backup holds at *rel* fails, read from the backup
    alone: ``missing``, ``checksum`` (not the bytes it recorded) or the
    stored-object rule's answer (:func:`_object_damage`), so an older backup
    that copied a damaged manifest by its own digest stops verifying too;
    :data:`UNREADABLE` when it could not be read at all. The offline
    verification of both backends asks this."""
    path = folder / rel
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return "missing"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return UNREADABLE
    try:
        actual = _sha256_file(path)
        if actual != expected:
            return "checksum"
        return _object_damage(path, rel, actual)
    except OSError:
        return UNREADABLE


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
        return authoritative_digests(cur.fetchall())


_VERSION_KEYS = ("tenant_id", "document_id", "version_id")


def newest_ready(rows: Any, *, keys: tuple[str, str, str] = _VERSION_KEYS) -> dict[tuple[str, str, str], dict]:
    """Per version, its ONE authoritative job's row among ready job rows
    (either store's, a backup's or a restored database's): the newest ready
    one by ``updated_at`` then ``id`` -- the order ``jobs.ready_parse`` reads
    (recheck 5: an older ready job of the version is never the published one)."""
    found: dict[tuple[str, str, str], dict] = {}
    ranked = sorted((dict(row) for row in rows), reverse=True,
                    key=lambda row: (str(row.get("updated_at") or ""), str(row.get("id") or "")))
    for row in ranked:
        found.setdefault((str(row[keys[0]]), str(row[keys[1]]), str(row[keys[2]])), row)
    return found


#: How a backup's ready inventory gives a version settled as unresolved --
#: never published, needs reprocessing -- in place of a digest: this prefix
#: and the reason its job's row stores (recheck 6, B2). Bound to the snapshot
#: like every inventory row (:func:`_queue_inventory_digest`).
UNRESOLVED_MARK = "unresolved:"
#: How it gives a version whose authoritative job's settlement contradicts
#: itself -- a reason beside a digest or an attempt, or a reason that is not
#: whole (``jobs.CONTRADICTORY``; recheck 7, R7-2): nothing can be proven of
#: it, and a backup that holds one is judged unknown -- kept and said, never
#: verified and never a failed run.
CONTRADICTORY_MARK = "contradictory:settlement"


def authoritative_digests(rows: Any, *, keys: tuple[str, str, str] = _VERSION_KEYS,
                          sha: str = "manifest_sha256", reason: str = "unresolved_reason") -> ReadyVersions:
    """:data:`ReadyVersions` of ready job rows: per version its authoritative
    job's (:func:`newest_ready`) digest when its record is whole
    (``jobs.publication_of``), :data:`UNRESOLVED_MARK` and the stored reason
    -- exactly as stored, never normalized -- when it is settled as
    unresolved, :data:`CONTRADICTORY_MARK` when its settlement contradicts
    itself, else ''."""
    from .jobs import CONTRADICTORY, UNRESOLVED, publication_of

    ready: ReadyVersions = {}
    for key, row in newest_ready(rows, keys=keys).items():
        stored = row.get(reason)
        record, state = publication_of(row.get("published_attempt"), row.get(sha), stored)
        if state == UNRESOLVED:
            ready[key] = UNRESOLVED_MARK + str(stored)
        elif state == CONTRADICTORY:
            ready[key] = CONTRADICTORY_MARK
        else:
            ready[key] = record.sha256 if record is not None else ""
    return ready


#: How a ready inventory's value stands (:func:`inventory_standing`).
STANDING_RECORDED, STANDING_UNRESOLVED, STANDING_UNRECORDED, STANDING_CONTRADICTORY = (
    "recorded", "unresolved", "unrecorded", "contradictory")


def inventory_standing(value: object) -> str:
    """How one ready version of a backup's inventory stands (recheck 6, B2):

    * ``recorded`` -- the digest of its published parse: its manifest is
      required and must be those bytes;
    * ``unresolved`` -- settled as never published (its job's row says why,
      and the backup carries the row): nothing of it is required, and a
      restore keeps it unresolved. Only a whole reason, exactly as a row
      stores it (``jobs.is_whole_reason``; recheck 7, R7-2);
    * ``contradictory`` -- :data:`CONTRADICTORY_MARK`: its settlement
      contradicts itself; the backup proves nothing and is judged unknown;
    * ``unrecorded`` -- anything else ('' -- no record and no reason -- the
      reason a backup's own copy gives such a job, ``UNRECORDED_AT_BACKUP``,
      or a mark that is not whole): the backup cannot prove it is complete."""
    from .jobs import UNRECORDED_AT_BACKUP, is_whole_reason

    if _is_recorded_digest(value):
        return STANDING_RECORDED
    if isinstance(value, str) and value.startswith(UNRESOLVED_MARK):
        reason = value[len(UNRESOLVED_MARK):]
        if is_whole_reason(reason) and reason != UNRECORDED_AT_BACKUP:
            return STANDING_UNRESOLVED
    if value == CONTRADICTORY_MARK:
        return STANDING_CONTRADICTORY
    return STANDING_UNRECORDED


def say_left_out(where: str, left_out: list[str]) -> None:
    """Say which damaged parses of versions needing reprocessing a backup
    left out (both formats; recheck 7, B2)."""
    if left_out:
        logger.warning("[%s] %d damaged parse(s) of document(s) that need reprocessing were left out of this "
                       "backup (none is required; Retry on the Documents page rebuilds each): %s",
                       where, len(left_out), ", ".join(left_out[:5]))


def say_contradictory(where: str, verification: dict[str, Any]) -> None:
    """Say that a backup holds ready versions whose settlement contradicts
    itself (both formats; recheck 7, R7-2): it is unknown, kept, and never
    displaces another."""
    if verification.get("contradictory"):
        logger.warning(
            "[%s] %d ready version(s) have a record of their parse that contradicts itself (a reason beside a "
            "digest or an attempt, or a reason that is not whole); nothing is published of them, this backup "
            "proves nothing about them and is kept unjudged, and no older backup is deleted for it: %s",
            where, len(verification["contradictory"]), ", ".join(verification["contradictory"][:5]))


def unresolved_versions(db_path: Path, *, snapshot: bool = True, dsn: str = "") -> set[tuple[str, str, str]]:
    """``(tenant, document, version)`` of every ready version settled as
    unresolved, by the queue a SQLite catalog *db_path* holds -- or the
    Postgres queue beside it, when *dsn* names it: a copy of their parse is
    not required, and a damaged one is left out (recheck 7, B2; the backup's
    and the migration export's rule)."""
    if dsn:
        ready: ReadyVersions = _ready_versions_from_postgres(dsn)
    else:
        conn = _open_snapshot(db_path, snapshot=snapshot)
        try:
            ready = _snapshot_ready(conn) or {}
        finally:
            conn.close()
    return {key for key, value in ready.items() if inventory_standing(value) == STANDING_UNRESOLVED}


def _snapshot_ready(conn: sqlite3.Connection) -> ReadyVersions | None:
    """The snapshot's own ready versions, by its own queue, of documents it
    has not deleted; None when the snapshot holds no queue."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='document_jobs'").fetchone():
        return None
    columns = {row[1] for row in conn.execute("PRAGMA table_info(document_jobs)")}
    sha = "j.manifest_sha256" if "manifest_sha256" in columns else "''"
    attempt = "j.published_attempt" if "published_attempt" in columns else "NULL"
    reason = "j.unresolved_reason" if "unresolved_reason" in columns else "''"
    conn.row_factory = sqlite3.Row
    try:
        return authoritative_digests(conn.execute(
            f"""SELECT j.id, j.tenant_id, j.document_id, j.version_id, {sha} AS manifest_sha256,
                      {attempt} AS published_attempt, {reason} AS unresolved_reason, j.updated_at
               FROM document_jobs j JOIN documents d
                 ON d.id=j.document_id AND d.tenant_id=j.tenant_id
               WHERE j.state='ready' AND d.deleted_at IS NULL"""  # noqa: S608 - fixed columns or literals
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


def _is_recorded_digest(value: object) -> bool:
    """Whether *value* is a recorded publication digest (the SHA-256 of a
    published manifest's bytes, ``PublishedParse``): '' -- a ready job an
    older build made, not recorded yet -- or anything else proves nothing."""
    from .models import is_sha256_hex

    return is_sha256_hex(value)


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
        # After every run that left a folder, verified or not: one rule for
        # both formats (recheck 5; ``prune_backups``).
        prune_backups(Path(dest_dir), Path(dest_dir).glob("document-pg-*"), retention=retention,
                      verify=backup_pg.verify_pg_document_backup, kind="Postgres document", prefix="document-pg-",
                      published=Path(report["path"]))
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
        partial = Path(dest_dir) / f".{name}.partial"
        begin_partial(partial)  # this run's own, marked (the leftover sweep's proof)
        out = partial

        # 1) Consistent DB snapshot FIRST (read lock → point-in-time).
        from kazma_core.memory.backup import backup_one

        db_dest = out / "documents.db"
        if not backup_one(db_src, db_dest):
            discard_partial(out, "documents.backup")
            return {"ok": False, "error": "documents.db snapshot failed"}
        if jobs_backend == "sqlite":
            # Before the copy is hashed: a ready job with no record and no
            # reason keeps its version unresolved in a store opened from this
            # copy, which never holds the staged parses the evidence rule
            # reads (recheck 6, B2). Such a backup is not verified.
            _settle_unrecorded_in_copy(db_dest)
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
                _digest, intact = copy_object(src, dst, rel_key, roots=(root, out))
                if not intact:
                    damaged.append(rel_key)
                copied += 1

        manifests_copied = 0
        left_out: list[str] = []
        for tenant, doc_id, ver_id in versions:
            places = object_places(manifest_rels, tenant, doc_id, ver_id)
            if places is None:
                continue
            rel = _held_rel(root, places)
            src = root / rel
            if not src.is_file():
                continue
            digest, intact = copy_object(src, out / rel, rel, roots=(root, out))
            recorded = required_ready.get((str(tenant), str(doc_id), str(ver_id)))
            if not intact and inventory_standing(recorded) == STANDING_UNRESOLVED:
                # A version settled as needing reprocessing requires no parse:
                # a damaged one in place is left out of the backup, never
                # listed, so it neither fails this backup nor comes back with
                # a restore (recheck 7, B2). An intact one is carried.
                (out / rel).unlink(missing_ok=True)
                left_out.append(rel)
                continue
            checksums[rel] = digest
            if not _is_recorded_digest(recorded):
                recorded = None  # no record, or settled as unresolved: copied as found
            if not intact or (recorded and checksums[rel] != recorded):
                # Whole and self-consistent is not enough: a ready version's
                # manifest is the bytes its ready job recorded.
                damaged.append(rel)
            manifests_copied += 1
        if damaged:
            logger.error("[documents.backup] %d stored document file(s) do not match their digest; "
                         "this backup is not verified and older backups are kept: %s",
                         len(damaged), ", ".join(damaged[:5]))
        say_left_out("documents.backup", left_out)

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
            # The writer's name for it: what proves a pruned folder a backup (recheck 9).
            "backup_id": name,
            "created_epoch": ts,
            "referenced_blobs": len(refs),
            "copied_blobs": copied,
            "manifests": manifests_copied,
            "verification": for_the_record(verification),
            **inventory,
            # Originals and manifests that did not match their digest when
            # copied: this backup never verifies, so it never displaces one.
            "damaged_at_backup": damaged,
            # Damaged parses of versions needing reprocessing, not carried.
            "left_out_damaged_unresolved": left_out,
        }
        atomic_write_text(out / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        out = finish_partial(out, out.with_name(name))
        if verification.get("unrecorded"):
            logger.warning(
                "[documents.backup] %d ready version(s) have no record of their published parse (an older "
                "build made them ready and the upgrade has not recorded them yet); this backup cannot prove "
                "it is complete, is not verified, and older backups are kept", len(verification["unrecorded"]))
        say_contradictory("documents.backup", verification)
        # After every run, verified or not: a backup goes only when enough
        # newer ones are verified, never an unknown one (recheck 5).
        _prune_old(Path(dest_dir), retention=retention, published=out)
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
            discard_partial(out, "documents.backup")
        return {"ok": False, "error": str(exc)[:200]}


def discard_partial(out: Path, where: str) -> None:
    """Remove a failed run's partial folder (either format's), and say so
    when anything of it is left (recheck 8, R8-4): a partial folder is
    never a backup, and one left behind is outside retention."""
    from kazma_core.migration.bundle import IN_USE_MARKER

    # Renamed out of the partial names first, with its deletion record, as a
    # pruned backup is (recheck 10, R10-4): what a removal cut short leaves
    # is then a ".deleting" folder the sweep can prove its own -- never an
    # empty partial folder, which a run just starting looks like.
    doomed = out.with_name(out.name + _DELETING)
    try:
        checked_child(out.parent, out.name).rename(checked_child(out.parent, doomed.name))
    except FileNotFoundError:
        doomed = out  # removed meanwhile
    except OSError:
        doomed = None
    if doomed is None:
        # Where it stands, keeping the run's mark: an empty partial folder
        # is what a run just starting looks like, so this one stays proven,
        # and goes by a rename at a later sweep.
        _remove_proofs_last(out, (IN_USE_MARKER,), keep=True)
    elif doomed != out:
        try:
            atomic_write_text(checked_child(doomed, _PRUNED_RECORD), json.dumps({"pruned": doomed.name[1:-len(_DELETING)],
                                                                   "at": time.time()}))
        except OSError:
            pass  # removed below all the same; the run's mark is removed last
        _remove_proofs_last(doomed, _deletion_proofs(doomed))
    with _RUNNING_LOCK:
        _RUNNING.discard(out.name)  # its run has ended: the sweep may judge it
    try:
        left = out.exists() or (doomed is not None and doomed.exists())
    except OSError:
        left = True
    if left:
        logger.warning("[%s] a failed backup's partial folder could not be removed; it is removed at a later "
                       "backup, once its run is gone: %s", where, out.name)


def _settle_unrecorded_in_copy(db_path: Path) -> int:
    """In a backup's OWN new copy of ``documents.db``, before it is hashed:
    each version's authoritative ready job with no record and no reason is
    given the reason ``jobs.UNRECORDED_AT_BACKUP`` (recheck 6, B2).

    The live store records such a job only from positive evidence, which
    includes the staged parses beside the version's manifest -- files no
    backup copies. A store opened from this copy would otherwise infer the
    published parse from what was copied; now it keeps the version
    unresolved until it is processed again. The copy's schema and triggers
    are this build's first (``jobs.DocumentJobRepository`` does the same when
    it opens a store). Nothing else opens the copy; it is left in rollback
    journal mode, with no ``-wal`` or ``-shm`` beside it. Returns how many
    jobs were given the reason."""
    from kazma_core.db.sqlite_columns import add_missing_columns

    from .jobs import UNRECORDED_AT_BACKUP, UNRESOLVED_COLUMN, _ensure_triggers

    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'document_jobs'").fetchone():
            return 0
        conn.execute("PRAGMA journal_mode=DELETE")
        add_missing_columns(conn, "document_jobs", [
            ("published_attempt", "INTEGER"),
            ("manifest_sha256", "TEXT NOT NULL DEFAULT ''"),
            (UNRESOLVED_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        ])
        _ensure_triggers(conn)
        with conn:  # the BEGIN inside: an error rolls it back
            conn.execute("BEGIN IMMEDIATE")
            settled = conn.execute(
                """UPDATE document_jobs SET unresolved_reason = ?
                   WHERE state = 'ready' AND manifest_sha256 = '' AND published_attempt IS NULL
                     AND unresolved_reason = ''
                     AND NOT EXISTS (SELECT 1 FROM document_jobs n
                         WHERE n.tenant_id = document_jobs.tenant_id AND n.document_id = document_jobs.document_id
                           AND n.version_id = document_jobs.version_id AND n.state = 'ready'
                           AND (n.updated_at > document_jobs.updated_at
                                OR (n.updated_at = document_jobs.updated_at AND n.id > document_jobs.id)))""",
                (UNRECORDED_AT_BACKUP,),
            ).rowcount
    finally:
        conn.close()
    if settled:
        logger.warning("[documents.backup] %d ready version(s) had no record of their published parse and no "
                       "reason; this backup's copy keeps each unresolved (a store opened from it needs them "
                       "processed again)", settled)
    return settled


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


def read_backup_manifest(out: Path) -> tuple[dict[str, Any] | None, str | None]:
    """``(manifest, None)`` of a backup's ``manifest.json``, or ``(None,
    why)`` when it cannot be read as an object -- absent, a read refused, or
    not JSON. Whatever the reason, what the backup is cannot be judged from
    it: retention keeps it (recheck 5, A1). Both formats ask this."""
    try:
        text = (out / "manifest.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing_backup_manifest"
    except (OSError, UnicodeDecodeError):
        return None, "unreadable_backup_manifest"
    try:
        stored = json.loads(text)
    except ValueError:
        return None, "invalid_backup_manifest"
    if not isinstance(stored, dict):
        return None, "invalid_backup_manifest"
    return stored, None


def _recorded_ok(stored: dict[str, Any]) -> bool | None:
    """What the run that wrote a backup recorded of itself: True or False
    (its own ``verification.ok``, written by that run -- False is its
    failure marker), None when it recorded neither."""
    verification = stored.get("verification")
    if isinstance(verification, dict) and isinstance(verification.get("ok"), bool):
        return bool(verification["ok"])
    return None


def _recorded_inventory(out: Path) -> dict[str, Any]:
    """What a backup recorded in its ``manifest.json``: its checksums, the
    problems of its queue inventory (:func:`_inventory_problems`), the
    queue's backend, the promotions and ready versions it held, the files
    that did not match their digest when copied, and what the run recorded
    of itself. The queue was elsewhere, or in the snapshot: which, and what
    it held, is known only from what the backup recorded, bound to its
    snapshot. Without that the snapshot cannot say what is required:
    unverifiable (recheck 2 and 3, D5) -- and a manifest that cannot be read
    makes the backup's standing unknown (``unreadable``; recheck 5, A1)."""
    found: dict[str, Any] = {"checksums": {}, "problems": [], "jobs_backend": None, "unreadable": [],
                             "promoted_versions": None, "ready_versions": None, "damaged_at_backup": [],
                             "recorded_ok": None}
    stored, why = read_backup_manifest(out)
    if stored is None:
        found["problems"].append(str(why))
        found["unreadable"].append("manifest.json")
        return found
    try:
        found["recorded_ok"] = _recorded_ok(stored)
        found["checksums"] = stored["checksums"]
        found["problems"] += _inventory_problems(stored)
        found["jobs_backend"] = stored.get("jobs_backend")
        if isinstance(stored.get("promoted_versions"), list):
            found["promoted_versions"] = {str(v) for v in stored["promoted_versions"]}
        if isinstance(stored.get("ready_versions"), list):
            found["ready_versions"] = _inventory_of(stored["ready_versions"])
        found["damaged_at_backup"] = [str(rel) for rel in stored.get("damaged_at_backup") or []]
    except (ValueError, KeyError, TypeError, AttributeError):
        found.update(checksums={}, problems=["invalid_backup_manifest"])
    return found


def _file_presence(path: Path) -> str | None:
    """``missing``, :data:`UNREADABLE` (its state could not be read), or
    None when *path* is a file."""
    try:
        return None if stat.S_ISREG(path.stat().st_mode) else "missing"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return UNREADABLE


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
    catalog's, :func:`_damaged_entries`); a ready version's manifest must be
    the bytes its ready job recorded.

    Two answers, judged apart (recheck 5): ``usable`` -- every file the
    backup recorded is there and intact by its own checksum, its snapshot
    among them -- and ``ok`` -- usable AND proven complete (the inventory,
    each ready version's recorded digest). ``unreadable``: what could not
    be read at all; the backup's standing is then unknown, never "failed".
    Returns ``{"ok", "usable", "checked", "missing", "corrupt",
    "invalid_inventory", "unrecorded", "unresolved", "contradictory",
    "unreadable", "recorded_ok"}``.
    """
    out = Path(backup_dir).resolve()
    invalid_inventory: list[str] = []
    unreadable: list[str] = []
    recorded_ok: bool | None = None
    jobs_backend: str | None = None
    if inventory is not None:
        invalid_inventory += _inventory_problems(inventory)
        jobs_backend = inventory.get("jobs_backend")
    if checksums is None:
        recorded_here = _recorded_inventory(out)
        checksums = recorded_here["checksums"]
        invalid_inventory += recorded_here["problems"]
        unreadable += recorded_here["unreadable"]
        recorded_ok = recorded_here["recorded_ok"]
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
    if "documents.db" not in checksums:
        invalid_inventory.append("metadata_not_checksummed")
    found = _Findings(invalid=invalid_inventory, unreadable=unreadable)
    _check_snapshot(out, checksums, found, promoted_versions=promoted_versions,
                    ready_versions=ready_versions, jobs_backend=jobs_backend)
    held = check_held_files(out, checksums, damaged_at_backup or [])
    found.invalid += held["problems"]
    found.unreadable += held["unreadable"]
    found.missing += held["missing"]
    found.corrupt += [rel for rel in held["corrupt"] if rel not in found.corrupt]
    if found.unrecorded:
        found.invalid.append("unrecorded_publication")
    if found.contradictory:
        found.invalid.append("contradictory_settlement")
    invalid_inventory = list(dict.fromkeys(found.invalid))
    unreadable = sorted(set(found.unreadable))
    usable = (not unreadable and not held["damaged"] and not found.snapshot_missing
              and "documents.db" in checksums
              and "missing_backup_manifest" not in invalid_inventory
              and "invalid_backup_manifest" not in invalid_inventory)
    return {
        "ok": usable and not found.missing and not found.corrupt and not invalid_inventory,
        "usable": usable,
        "checked": len(checksums),
        "missing": sorted(set(found.missing))[:50],
        "corrupt": found.corrupt[:50],
        "invalid_inventory": invalid_inventory[:50],
        "unrecorded": sorted(set(found.unrecorded))[:50],
        # Ready versions settled as needing reprocessing: carried, and kept
        # unresolved by a restore; not a problem of the backup (recheck 6, B2).
        "unresolved": sorted(set(found.unresolved))[:50],
        # Ready versions whose settlement contradicts itself: the backup is
        # unknown to retention (recheck 7, R7-2).
        "contradictory": sorted(set(found.contradictory))[:50],
        "unreadable": unreadable[:50],
        "recorded_ok": recorded_ok,
        **_retention_sets(found.unresolved, checksums),
    }


#: What a verification answers for retention alone, in full (recheck 8, R8-1
#: and R8-2): never written into a backup's manifest (:func:`for_the_record`).
_RETENTION_ONLY = ("unresolved_versions", "parses_held")


def _retention_sets(unresolved: Iterable[str], checksums: dict[str, Any]) -> dict[str, list[str]]:
    """Every ``document/version`` the verification found settled unresolved
    (filtered as it filtered them: live versions only), and every one whose
    parse the backup holds by the checksums it verified -- uncut, read ONCE,
    so retention never reads the backup's manifest a second time and never
    takes the 50-entry display lists, or a raw inventory, for the whole."""
    from .storage import manifest_identity

    held = {"/".join(identity) for rel in checksums
            if isinstance(rel, str) and (identity := manifest_identity(rel)) is not None}
    return {"unresolved_versions": sorted(set(unresolved)), "parses_held": sorted(held)}


def for_the_record(verification: dict[str, Any]) -> dict[str, Any]:
    """*verification* as a backup's manifest and its report keep it: without
    the full sets only retention reads (:data:`_RETENTION_ONLY`)."""
    return {key: value for key, value in verification.items() if key not in _RETENTION_ONLY}


class _Findings:
    """What one verification of a SQLite backup found, as it goes."""

    def __init__(self, *, invalid: list[str], unreadable: list[str]) -> None:
        self.invalid = invalid
        self.unreadable = unreadable
        self.missing: list[str] = []
        self.corrupt: list[str] = []
        self.unrecorded: list[str] = []
        self.unresolved: list[str] = []
        self.contradictory: list[str] = []
        self.snapshot_missing = False


def _check_snapshot(
    out: Path, checksums: dict[str, str], found: _Findings, *, promoted_versions: set[str] | None,
    ready_versions: ReadyVersions | None, jobs_backend: str | None,
) -> None:
    """What the backup's own snapshot requires, derived from it (an omitted
    inventory entry must not make a referenced object optional): each
    required object checksummed, and each ready version's manifest the bytes
    its authoritative job recorded -- one with no whole record proves
    nothing complete (recheck 4, Z1). A snapshot that cannot be read is an
    uncertain verification (``unreadable``), never a failed one (recheck 5)."""
    db_path = out / "documents.db"
    presence = _file_presence(db_path)
    if presence is not None:
        found.unreadable += ["documents.db"] if presence == UNREADABLE else []
        if presence == "missing":
            found.missing.append("documents.db")
            found.snapshot_missing = True
        return
    try:
        from .storage import blob_rels, manifest_rels

        refs, _versions = _read_references(db_path, promoted_versions=promoted_versions)
        # A required object may be held at any of its places: the root (a
        # backup taken before Spaces was enforced, or by an older build) or
        # its space's folder (after).
        required = {places for tenant, sha, kind in refs
                    if (places := object_places(blob_rels, tenant, kind, sha)) is not None}
        recorded: dict[tuple[str, ...], str] = {}
        conn = _open_snapshot(db_path)
        try:
            own = _snapshot_ready(conn)
            if jobs_backend == "sqlite" and own is None and _live_versions(conn):
                # Said to be in the snapshot, and the snapshot holds live
                # versions and no queue: a lost or wrong marker.
                found.invalid.append("queue_not_in_snapshot")
            elif jobs_backend == "sqlite" and ready_versions is not None and own is not None and (
                    ready_versions != own):
                found.invalid.append("queue_inventory_mismatch")
            for (tenant, doc, ver), sha in _ready_in_snapshot(conn, ready_versions).items():
                places = object_places(manifest_rels, tenant, doc, ver)
                if places is None:
                    continue
                standing = inventory_standing(sha)
                if standing == STANDING_UNRESOLVED:
                    # Settled as never published, why in its job's row, which
                    # the snapshot holds: nothing of it is required (recheck 6, B2).
                    found.unresolved.append(f"{doc}/{ver}")
                    continue
                if standing == STANDING_CONTRADICTORY:
                    # Its settlement contradicts itself: which parse it needs
                    # is unknown, and so is the backup (recheck 7, R7-2).
                    found.contradictory.append(f"{doc}/{ver}")
                    continue
                required.add(places)
                if standing == STANDING_RECORDED:
                    recorded[places] = sha
                else:
                    found.unrecorded.append(f"{doc}/{ver}")
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        # The snapshot hashed as recorded and still could not be read.
        found.invalid.append("metadata_snapshot_unreadable")
        found.unreadable.append("documents.db")
        return
    except ValueError:
        found.invalid.append("metadata_snapshot_unreadable")
        return
    for candidates in sorted(required):
        rel = next((c for c in candidates if c in checksums), candidates[0])
        if rel not in checksums:
            found.invalid.append("required_object_not_checksummed:" + rel)
            if _file_presence(out / rel) == "missing":
                found.missing.append(rel)
        elif candidates in recorded and checksums[rel] != recorded[candidates]:
            # Held, whole and consistent with itself, but not the parse its
            # ready job recorded (recheck 3).
            found.corrupt.append(rel)


def check_held_files(out: Path, checksums: dict[str, Any], damaged_at_backup: list[str]) -> dict[str, list[str]]:
    """Every file a backup recorded, read from the backup alone (both
    formats): ``missing``, ``corrupt`` (not its own checksum, or the
    stored-object rule), ``unreadable`` (could not be read at all),
    ``problems`` (an entry that is not a path and a digest, or one outside
    the backup) and ``damaged`` -- what makes the backup not usable: any of
    those, a blob recorded by a digest other than its name, or a file that
    did not match its digest when it was copied (recheck 5, A2)."""
    found: dict[str, list[str]] = {"missing": [], "corrupt": [], "unreadable": [], "problems": [], "damaged": []}
    for rel, expected in checksums.items():
        if not isinstance(rel, str) or not isinstance(expected, str) or len(expected) != 64:
            found["problems"].append("invalid_checksum_entry")
            found["damaged"].append(str(rel))
            continue
        try:
            checked_child(out, rel)
        except (OSError, RuntimeError, ValueError):
            found["problems"].append("unsafe_inventory_path")
            found["damaged"].append(rel)
            continue
        damage = _held_object_damage(out, rel, expected)
        if damage == UNREADABLE:
            found["unreadable"].append(rel)
            continue
        if damage is not None:
            found["damaged"].append(rel)
            found["missing" if damage == "missing" else "corrupt"].append(rel)
    named = [*_damaged_entries(checksums), *map(str, damaged_at_backup)]
    found["damaged"] += named
    found["corrupt"] += [rel for rel in named if rel not in found["corrupt"]]
    return found


#: How retention sees one backup folder (recheck 5; :func:`_standing_of`).
VERIFIED, USABLE, FAILED, DAMAGED, UNKNOWN = "verified", "usable", "failed", "damaged", "unknown"

#: Positively failed runs kept beside the rest, for the operator to look
#: into: at most this many, the newest, and none older than
#: :data:`FAILED_BACKUP_MAX_AGE_S` (recheck 4: a store whose backups kept
#: failing grew a folder per run, without bound). Never a usable or an
#: unknown one (recheck 5).
FAILED_BACKUPS_KEPT = 2
FAILED_BACKUP_MAX_AGE_S = 14 * 24 * 3600


def _standing_of(verification: dict[str, Any]) -> str:
    """What one backup is to retention, from its verification (either
    format's), judged in this order (recheck 5):

    * :data:`UNKNOWN` -- anything could not be read (its manifest, a file,
      its snapshot), or a ready version's settlement contradicts itself
      (``contradictory``; recheck 7, R7-2): kept, said, judged again at the
      next run; never a failed run, never verified.
    * :data:`VERIFIED` -- usable and proven complete under these rules.
    * :data:`USABLE` -- every file it recorded is there and intact by its
      own checksum, but it cannot prove it is complete (an older format, a
      ready version with no whole record).
    * :data:`FAILED` -- not usable, and the run that wrote it recorded that
      it failed (its own ``verification.ok`` False).
    * :data:`DAMAGED` -- not usable, with no failure marker of its own (it
      was whole when written, or its writer said nothing).
    """
    if verification.get("unreadable") or verification.get("contradictory"):
        return UNKNOWN
    if verification.get("ok") is True and verification.get("usable", True) is not False:
        return VERIFIED
    if verification.get("usable") is True:
        return USABLE
    if verification.get("recorded_ok") is False:
        return FAILED
    return DAMAGED


def prune_backups(
    dest_dir: Path, folders: Iterable[Path], *, retention: int, verify: Callable[[Path], dict[str, Any]],
    now: float | None = None, kind: str = "documents", prefix: str = "",
    published: Path | None = None,
) -> int:
    """Remove the backup *folders* of *dest_dir* (one format's, *verify* its
    verification) the retention no longer keeps: the one rule of both
    formats (recheck 5). Returns how many were removed.

    * A backup is removed only when it is positively known to be
      superseded: at least *retention* NEWER backups are verified under
      these rules, and it is not the newest usable recovery point (verified
      or usable). So the newest usable backup is kept until a newer one is
      verified, and a damaged copy never displaces an intact one (A2).
    * :data:`UNKNOWN` (an age, a manifest or a file that could not be read,
      any uncertain verification) is never removed and never counted as a
      failed run: kept, said, judged again at the next run (A1).
    * Only a positively failed run (:data:`FAILED`: not usable, its own
      failure marker) is also bounded: at most
      :data:`FAILED_BACKUPS_KEPT`, none older than
      :data:`FAILED_BACKUP_MAX_AGE_S`.
    * Being verified is not being a successor (recheck 7, R7-3): a
      superseded usable backup that holds the only parse left of a version
      the newest verified backup lists as needing reprocessing is kept --
      the newest such holder, one per version -- until a newer verified
      backup no longer lists it so (Retry published its rebuild, or the
      document was deleted).

    When backups pile up because they cannot be judged or proven complete,
    retention says so through ``backup.documents_kept`` instead of deleting.

    A backup is deleted by renaming it out of the backup names first
    (:func:`_delete_backup`), so a deletion cut short never leaves a folder
    judged as a damaged backup under its own name; with *prefix* (the
    format's folder names) what earlier runs left -- a deletion cut short,
    an abandoned partial run -- is removed after (:func:`_sweep_leftovers`).
    """
    parent = dest_dir.resolve()
    moment = time.time() if now is None else now
    ages: dict[Path, float] = {}
    standing: dict[Path, str] = {}
    checks: dict[Path, dict[str, Any]] = {}
    unknown: dict[str, str] = {}
    for path in folders:
        try:
            if not path.is_dir() or path.resolve().parent != parent:
                continue
            ages[path] = path.stat().st_mtime
        except OSError as exc:
            unknown[path.name] = type(exc).__name__
            continue
        checked: dict[str, Any] = {}
        try:
            checked = checks[path] = verify(path)
            standing[path] = _standing_of(checked)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error) as exc:
            # An uncertain verification is unknown, never a failure.
            standing[path] = UNKNOWN
            unknown[path.name] = type(exc).__name__
        if standing[path] == UNKNOWN:
            unknown.setdefault(path.name, "a settlement that contradicts itself" if checked.get("contradictory")
                               else "unreadable")

    def newest_first(paths: Any) -> list[Path]:
        return sorted(paths, key=lambda p: ages[p], reverse=True)

    window = max(1, int(retention))
    verified = newest_first(p for p in standing if standing[p] == VERIFIED)
    usable = newest_first(p for p in standing if standing[p] in (VERIFIED, USABLE))
    newest_usable = usable[0] if usable else None

    def superseded(path: Path) -> bool:
        newer = sum(1 for other in verified if ages[other] > ages[path])
        return newer >= window and path != newest_usable

    stale = [p for p in standing if standing[p] != UNKNOWN and superseded(p)]
    if verified:
        _keep_last_parses(stale, standing, newest_first, verified[0], checks, kind=kind)
    failed = newest_first(p for p in standing if standing[p] == FAILED and p not in stale)
    stale += [p for n, p in enumerate(failed)
              if n >= FAILED_BACKUPS_KEPT or moment - ages[p] > FAILED_BACKUP_MAX_AGE_S]
    # A clock correction can put an earlier backup ahead of this run.
    # Never prune the path the caller is about to return. The next run
    # will judge it again with the rest of the recovery points.
    if published is not None:
        stale = [p for p in stale if p.name != published.name]
    deleted = sum(1 for folder in stale if _delete_backup(folder))
    _say_what_is_kept(kind, unknown, [p for p in standing if p not in stale and standing[p] != VERIFIED],
                      window=window)
    if prefix:
        _sweep_leftovers(parent, prefix, moment)
    return deleted


#: What a backup folder is renamed to before it is deleted (recheck 8, the
#: failure matrix): a deletion cut short part way leaves a folder no longer
#: named as a backup, never one judged unreadable or damaged -- kept and
#: alerted on for ever -- under its own name.
_DELETING = ".deleting"
#: The record retention writes into a backup folder before renaming it out
#: of the backup names, naming the folder (recheck 9, R9-2): a ``.deleting``
#: folder is removed only with it. Removed last, so a removal cut short
#: still carries it. Any hidden folder named like a leftover was removed --
#: an operator's own recovery copy among them.
_PRUNED_RECORD = ".kazma-pruned"
#: The run part of every name the writers make (``<epoch>-<12 hex>``):
#: ``perform_document_backup`` and ``backup_pg.perform_pg_document_backup``.
_RUN_NAME = r"[0-9]+-[0-9a-f]{12}"
#: An empty partial folder older than this is a removal's leftover (a
#: writer marks its folder the moment it makes it).
EMPTY_PARTIAL_S = 24 * 3600
#: The partial folders this process's backup runs are writing now.
_RUNNING: set[str] = set()
_RUNNING_LOCK = threading.Lock()


def begin_partial(out: Path) -> None:
    """Make a backup run's partial folder *out*, which must not exist, and
    mark it as this run's (``migration.bundle.mark_working_folder``: host,
    pid and start). The leftover sweep removes a partial folder only with
    that mark, once its run is gone (recheck 9, R9-2). A folder made but not
    marked is taken out again here."""
    from kazma_core.migration.bundle import mark_working_folder

    checked_child(out.parent, out.name).mkdir(parents=True, exist_ok=False)
    with _RUNNING_LOCK:
        _RUNNING.add(out.name)
    marked = False
    try:
        mark_working_folder(out)
        marked = True
    finally:
        if not marked:
            discard_partial(out, "documents.backup")


def finish_partial(out: Path, final: Path) -> Path:
    """The run writing *out* is done: renamed to *final* -- a backup -- and
    its mark taken off (a mark left behind in a backup is never read)."""
    from kazma_core.migration.bundle import release_working_folder

    try:
        if out.parent != final.parent:
            raise OSError("a finished backup must stay in its original folder")
        checked_child(out.parent, out.name).rename(checked_child(out.parent, final.name))
    finally:
        with _RUNNING_LOCK:
            _RUNNING.discard(out.name)
    release_working_folder(final)
    return final


def _delete_backup(folder: Path) -> bool:
    """Delete one backup folder retention no longer keeps: renamed out of
    the backup names first (one step; nothing is written into it before,
    which would make it the newest by its time), its deletion record then
    written into it, then removed. Whether it is no longer a backup."""
    doomed = folder.with_name(f".{folder.name}{_DELETING}")
    try:
        checked_child(folder.parent, folder.name).rename(checked_child(folder.parent, doomed.name))
    except OSError:
        logger.warning("[documents.backup] could not prune %s; it is judged again at the next run", folder.name,
                       exc_info=True)
        return False
    try:
        atomic_write_text(checked_child(doomed, _PRUNED_RECORD), json.dumps({"pruned": folder.name, "at": time.time()}))
    except OSError:
        # Its own manifest still names it (removed last of all but the
        # record): a removal cut short is still provably a backup's.
        logger.warning("[documents.backup] a pruned backup's deletion record could not be written: %s",
                       doomed.name, exc_info=True)
    _remove_doomed(doomed)
    return True


def _deletion_proofs(doomed: Path) -> tuple[str, ...]:
    """Preserve the original proof on every retry, even if the rename
    succeeded and the process died before writing the deletion record."""
    from kazma_core.migration.bundle import IN_USE_MARKER

    original = IN_USE_MARKER if doomed.name.endswith(".partial" + _DELETING) else "manifest.json"
    return original, _PRUNED_RECORD


def _remove_proofs_last(folder: Path, proofs: tuple[str, ...], *, keep: bool = False) -> None:
    """Remove *folder*, the files that prove whose it is (*proofs*) last
    and only once nothing else is left: a removal cut short keeps them, so
    the next sweep can still prove the folder Kazma's (recheck 9). *keep*:
    everything but the proofs, which stay with the folder."""
    try:
        folder = checked_child(folder.parent, folder.name)
        for entry in list(folder.iterdir()):
            if entry.name in proofs:
                continue
            entry = checked_child(folder, entry.name)
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        if keep or any(entry.name not in proofs for entry in folder.iterdir()):
            return  # kept, or something is left: the proofs stay with it
        for name in proofs:
            checked_child(folder, name).unlink(missing_ok=True)
        checked_child(folder.parent, folder.name).rmdir()
    except OSError:
        pass  # what is left is said by the caller, and removed at the next run


def _remove_doomed(doomed: Path) -> None:
    """Remove a pruned folder, what proves it a backup last."""
    _remove_proofs_last(doomed, _deletion_proofs(doomed))
    try:
        left = doomed.exists()
    except OSError:
        left = True  # its state cannot be read: said, and tried again at the next run
    if left:
        logger.warning("[documents.backup] a pruned backup could not be removed completely; it is removed at the "
                       "next run: %s", doomed.name)


def _pruned_here(entry: Path, partial: re.Pattern[str]) -> bool:
    """Whether *entry* (``.<name>.deleting``) is a backup retention renamed
    to delete: its deletion record names it, or its own manifest does (the
    writer's: ``backup_id``). One with neither is removed only when it is
    empty (``rmdir``)."""
    if entry.is_symlink() or not entry.is_dir():
        return False
    original = entry.name.removesuffix(_DELETING)
    name = original[1:]

    def matches(proof: str, key: str) -> bool:
        try:
            record = json.loads((entry / proof).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(record, dict) and record.get(key) == name

    if matches(_PRUNED_RECORD, "pruned"):
        return True
    if name.endswith(".partial"):
        if partial.fullmatch(original) and _abandoned(entry):
            return True
    elif matches("manifest.json", "backup_id"):
        return True
    _remove_if_empty(entry)
    return False


def _run_mark(entry: Path) -> dict[str, Any] | None:
    """The writer's mark in the partial folder *entry*, or None when there
    is none whole to read."""
    from kazma_core.migration.bundle import IN_USE_MARKER

    try:
        owner = json.loads((entry / IN_USE_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return owner if isinstance(owner, dict) else None


def _abandoned(entry: Path) -> bool:
    """Whether the partial folder *entry* is a run that is gone, from
    positive evidence only: its writer's mark, read once, names a process
    no longer running it -- this process's runs are :data:`_RUNNING`;
    another's by ``migration.bundle.owner_in_use``, judged from that one
    record -- and the mark read again afterwards is the same record. A mark
    that cannot be read, or that vanished or changed meanwhile, is a run
    that may still be going (recheck 10, R10-4: a second look for the mark
    that answered "absent" was taken for a writer that had died, and a live
    backup's folder was removed). The folder's times are no evidence: a
    removal cut short changed them."""
    from kazma_core import process_start
    from kazma_core.migration.bundle import owner_in_use

    if entry.is_symlink() or not entry.is_dir():
        return False
    with _RUNNING_LOCK:
        if entry.name in _RUNNING:
            return False
    owner = _run_mark(entry)
    if owner is None:
        return False  # no whole mark: not a run Kazma can prove it made, or one still writing it
    mine = process_start.is_this_process(owner.get("pid"), owner.get("started"), owner.get("stamp"))
    if not mine and owner_in_use(owner):
        return False
    with _RUNNING_LOCK:
        if entry.name in _RUNNING:
            return False
    return _run_mark(entry) == owner


def _remove_if_empty(entry: Path) -> None:
    """``rmdir``: only an empty folder goes, so nothing of anybody's."""
    try:
        entry.rmdir()
    except OSError:
        pass


def _sweep_leftovers(dest_dir: Path, prefix: str, now: float) -> None:
    """What earlier runs of this format provably left beside its backups
    (recheck 9, R9-2): a pruned folder whose removal was cut short, by the
    deletion record its pruner wrote or its own manifest naming it
    (:func:`_pruned_here`), and a run's partial folder -- the name the
    writers make, their mark, the run gone (:func:`_abandoned`). An empty
    pruned folder goes too; an empty partial one only once a day old
    (:data:`EMPTY_PARTIAL_S`: a writer makes its folder, then marks it).
    Anything else beside the backups is not Kazma's to remove -- an
    operator's own copy, another tool's folder -- and is left, said."""
    partial = re.compile(rf"\.{re.escape(prefix)}{_RUN_NAME}\.partial")
    try:
        entries = [entry for entry in dest_dir.iterdir() if entry.name.startswith(f".{prefix}")]
    except OSError:
        logger.warning("[documents.backup] the backups folder could not be listed for leftovers", exc_info=True)
        return
    for entry in entries:
        try:
            if entry.name.endswith(_DELETING) and _pruned_here(entry, partial):
                _remove_doomed(entry)
            elif partial.fullmatch(entry.name):
                if _abandoned(entry):
                    discard_partial(entry, "documents.backup")
                elif now - entry.stat().st_mtime > EMPTY_PARTIAL_S:
                    # Empty and untouched for a day: what a removal cut short
                    # after its mark left. A writer marks its folder at once,
                    # so a new empty one is a run starting, never touched.
                    _remove_if_empty(entry)
            elif entry.exists():
                logger.info("[documents.backup] a folder beside the backups is not one Kazma can prove it left; "
                            "it is left as it is: %s", entry.name)
        except OSError:
            logger.warning("[documents.backup] a leftover folder could not be judged: %s", entry.name)


#: How many entries a verification's lists hold at most (the rest is cut).
_LISTED = 50


def _still_unresolved(checked: dict[str, Any]) -> set[str] | None:
    """``document/version`` of every ready version the newest verified
    backup's verification (*checked*) found settled unresolved -- filtered
    as it filtered them, live versions only -- in full
    (``unresolved_versions``; recheck 8, R8-2: past the 50-entry display
    list the backup's raw inventory was read instead, and a deleted
    document's version, which the verification had left out, pinned an old
    backup for ever). None when the verification does not say it in full:
    what still needs reprocessing is then unknown."""
    full = checked.get("unresolved_versions")
    if isinstance(full, list):
        return {str(item) for item in full}
    listed = [str(item) for item in checked.get("unresolved") or []]
    return set(listed) if len(listed) < _LISTED else None


def _parses_held(checked: dict[str, Any], versions: set[str]) -> set[str] | None:
    """Which of *versions* (``document/version``) a backup holds a parse of,
    by the checksums its verification (*checked*) read and verified
    (``parses_held``); None when the verification does not say. Read once,
    by that verification (recheck 8, R8-1: a second read of the manifest
    that failed answered "all of them", and an older backup holding the
    only parse left was deleted as covered)."""
    held = checked.get("parses_held")
    if not isinstance(held, list):
        return None
    return {str(item) for item in held} & versions


def _keep_last_parses(
    stale: list[Path], standing: dict[Path, str], newest_first: Callable[[Any], list[Path]],
    newest_verified: Path, checks: dict[Path, dict[str, Any]], *, kind: str,
) -> None:
    """Take out of *stale* each superseded usable backup holding the only
    parse left of a version still needing reprocessing (recheck 7, R7-3):
    a backup that verifies is not, by that, a successor of one holding a
    readable parse the newer ones do not. A version still needs it while
    the newest verified backup (*newest_verified*; *checks* holds each
    backup's verification) carries it as settled unresolved; the newest
    holder is kept, one per version, and goes once a newer verified backup
    carries the version otherwise (its rebuild recorded, or it was
    deleted).

    Coverage is what each verification read, never read again (recheck 8):
    a kept backup whose holdings are not known covers nothing, and a
    superseded one whose holdings are not known is kept while anything
    still needs reprocessing."""
    pending = _still_unresolved(checks.get(newest_verified, {}))
    candidates = [p for p in stale if standing[p] in (VERIFIED, USABLE)]
    if pending is None:
        # What still needs reprocessing cannot be read: nothing usable goes.
        for path in candidates:
            stale.remove(path)
        if candidates:
            logger.warning("[documents.backup] the newest verified %s backup's inventory could not be read; "
                           "%d older usable backup(s) are kept", kind, len(candidates))
        return
    if not pending or not candidates:
        return
    covered: set[str] = set()
    for path in standing:
        if path not in stale and standing[path] in (VERIFIED, USABLE):
            covered |= _parses_held(checks.get(path, {}), pending) or set()
    for path in newest_first(candidates):
        held = _parses_held(checks.get(path, {}), pending)
        if held is None:
            # It may hold what is needed: kept, and it covers nothing.
            stale.remove(path)
            logger.warning("[documents.backup] a %s backup is kept beyond the window: what it holds is not "
                           "known, and %d document version(s) need reprocessing: %s", kind, len(pending), path.name)
            continue
        needed = held - covered
        if needed:
            stale.remove(path)
            covered |= needed
            logger.warning("[documents.backup] a %s backup is kept beyond the window: it holds the only parse "
                           "left of %d document version(s) that need reprocessing; it goes once a newer "
                           "verified backup holds their rebuild: %s", kind, len(needed), path.name)


def _say_what_is_kept(kind: str, unknown: dict[str, str], unproven: list[Path], *, window: int) -> None:
    """Warn of backups retention keeps because it cannot judge them
    (unknown), and alert when they -- or backups that are not verified --
    pile up past what the rule itself keeps, instead of deleting them."""
    for name, why in sorted(unknown.items()):
        logger.warning("[documents.backup] a %s backup could not be judged (%s) and is kept; it is judged again "
                       "at the next run: %s", kind, why, name)
    piled = len(unproven) > window + FAILED_BACKUPS_KEPT
    if not unknown and not piled:
        return
    detail = (f"{len(unknown)} {kind} backup(s) could not be read and are kept; "
              f"{len(unproven)} kept that are not verified (the rule keeps {window} verified and "
              f"{FAILED_BACKUPS_KEPT} failed ones). Look into the backups folder; a document that needs "
              "reprocessing keeps every backup from verifying until it is processed again.")
    logger.warning("[documents.backup] %s", detail)
    try:
        from kazma_core.observability.ops_alerts import alert

        alert("backup.documents_kept", "Document backups are kept that cannot be read or proven complete",
              detail, severity="warn")
    except (ImportError, OSError, RuntimeError, ValueError):  # an alert never fails a backup
        logger.warning("[documents.backup] the kept-backups alert was not raised", exc_info=True)


def _prune_old(dest_dir: Path, *, retention: int, published: Path | None = None) -> int:
    """The SQLite store's backups by :func:`prune_backups`."""
    return prune_backups(dest_dir, dest_dir.glob("document-store-*"), retention=retention,
                         verify=lambda folder: verify_document_backup(backup_dir=folder), prefix="document-store-",
                         published=published)
