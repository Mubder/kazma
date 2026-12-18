"""Coordinated backup and restore of a Postgres-backed document store.

2026-10-13 (F06). Native document backup was SQLite-only: on Postgres
metadata it refused, and the Postgres dump and the content files were copied
by separate jobs at different times, so nothing proved that the files a dump
references were in the backup beside it.

One point in time for both halves:

1. A ``REPEATABLE READ`` transaction exports its snapshot
   (``pg_export_snapshot``) and, inside that snapshot, reads which content
   blobs and manifests the document tables reference.
2. Those blobs are PINNED (``<storage root>/.backup-pins``): garbage
   collection re-checks the pins before it deletes, so a blob the snapshot
   references survives until it is copied even if it was unreferenced since.
3. ``pg_dump --snapshot`` dumps the document tables AS OF that snapshot
   while the exporting transaction stays open.
4. The referenced blobs and manifests are copied with checksums; the
   snapshot's row counts, time and WAL position are recorded.

Verification re-derives nothing from the live store: the backup's own
manifest names every required object and checksum. A restore goes into an
EMPTY target database and storage root, re-checks every table's row count
against the snapshot, and prepares the restored state for a new process:
leases held by the dead source expire at once, and intake reservations the
source never finished are marked as restored so the recovery rolls them
back (their publisher can never resume against this database).

RPO is the time between the snapshot and the previous successful backup
(the schedule); the backup records the snapshot time so the loss window is
known exactly. RTO is measured by the restore drill
(``tests/test_document_pg_backup_restore.py``), not asserted here.

The knowledge index (library chunks in the settings store, vectors in
Chroma) is a separate store and is NOT in this backup: a restored document
that was indexed keeps its ``document_chunks`` provenance, and the service
re-publishes it from its own manifest at the next start
(``DocumentIngestionService.reconcile_index``); the restore report lists
them under ``reindex_required``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from kazma_core.atomic_files import atomic_write_text

from .backup import (
    INVENTORY_FIELDS,
    STANDING_CONTRADICTORY,
    STANDING_RECORDED,
    STANDING_UNRESOLVED,
    _inventory_of,
    _inventory_problems,
    _inventory_rows,
    _queue_inventory_digest,
    _recorded_ok,
    _retention_sets,
    authoritative_digests,
    check_held_files,
    copy_object,
    discard_partial,
    for_the_record,
    inventory_standing,
    newest_ready,
    object_places,
    read_backup_manifest,
    say_contradictory,
    say_left_out,
)
from .storage import blob_digest, manifest_rels

logger = logging.getLogger(__name__)

__all__ = [
    "DOCUMENT_PG_TABLES",
    "backup_pins",
    "perform_pg_document_backup",
    "restore_pg_document_backup",
    "verify_pg_document_backup",
]

FORMAT = "kazma-document-pg-backup/1"
#: Every Postgres table the document store owns (a subset of KAZMA_PG_TABLES).
DOCUMENT_PG_TABLES = (
    "documents",
    "document_blobs",
    "document_versions",
    "document_artifacts",
    "document_acl",
    "document_tombstones",
    "document_chunks",
    "document_audit_events",
    "document_jobs",
    "document_job_events",
    "document_intake_reservations",
    "document_intake_mutex",
)
#: The dump's name in a backup, and its checksum's entry.
_DUMP = "documents.pgdump"
_PIN_DIR = ".backup-pins"
#: A pin older than this was left by a backup that died; it protects nothing.
_PIN_MAX_AGE_SECONDS = 24 * 3600
_CHUNK = 1 << 20
_ACTIVE_STATES = ("validating", "parsing", "ocr_running", "normalizing", "indexing", "verifying")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def held_paths(root: Path, refs: dict[str, Any]) -> dict[tuple[str, ...], str]:
    """Where each object the snapshot needs is held now: the first of its
    places (``storage.blob_rels``) that holds it. A backup and an export
    record each file there, so a backup taken before Spaces is enforced has
    the shape it had before Spaces (every file in the root), and after, a
    space's files are under its folder (Spaces S1-12)."""
    from .storage import first_present

    return {places: first_present(root, places)
            for places in refs["blobs"] | refs["manifests"] | refs["required_manifests"]}


# ── garbage-collection pins ────────────────────────────────────────────────


def backup_pins(storage_root: str | Path, *, now: float | None = None) -> set[str]:
    """Relative paths (blobs and manifests) a running backup still needs.

    Garbage collection asks this immediately before each deletion.
    """
    base = Path(storage_root) / _PIN_DIR
    if not base.is_dir():
        return set()
    cutoff = (now if now is not None else time.time()) - _PIN_MAX_AGE_SECONDS
    pinned: set[str] = set()
    for entry in base.glob("*.json"):
        try:
            if entry.stat().st_mtime < cutoff:
                continue
            pinned.update(json.loads(entry.read_text(encoding="utf-8")).get("paths", []))
        except (OSError, ValueError, AttributeError):
            continue  # unreadable pin: the backup's own verification still decides
    return pinned


def _write_pin(storage_root: Path, backup_id: str, paths: list[str]) -> Path:
    base = storage_root / _PIN_DIR
    base.mkdir(parents=True, exist_ok=True)
    pin = base / f"{backup_id}.json"
    temp = pin.with_suffix(".tmp")
    temp.write_text(json.dumps({"paths": sorted(paths)}), encoding="utf-8")
    temp.replace(pin)
    return pin


# ── backup ─────────────────────────────────────────────────────────────────


def _snapshot_references(cur: Any) -> dict[str, Any]:
    """What the snapshot's live documents need, read inside the snapshot:
    each object as the tuple of the places it can be (its space's folder,
    then the root; :func:`held_paths` says which holds it)."""
    cur.execute(
        """SELECT DISTINCT v.tenant_id AS tenant, v.source_sha256 AS sha
           FROM document_versions v
           JOIN documents d ON d.id = v.document_id AND d.tenant_id = v.tenant_id
           JOIN document_jobs j ON j.version_id = v.id AND j.tenant_id = v.tenant_id
           JOIN document_job_events e ON e.job_id = j.id AND e.tenant_id = j.tenant_id
           WHERE d.deleted_at IS NULL AND e.to_state IN ('ready_to_parse', 'ocr_required')"""
    )
    # A space's own promotions (tenant, digest): the same bytes validated in
    # another space say nothing of this one's copy, which may still be only
    # in quarantine in its own folder.
    promoted = {(row["tenant"], row["sha"]) for row in cur.fetchall()}
    cur.execute(
        """SELECT DISTINCT b.tenant_id AS tenant, b.sha256 AS sha, b.storage_kind AS kind,
                  'source' AS origin
           FROM document_blobs b
           JOIN document_versions v ON v.source_blob_id = b.id AND v.tenant_id = b.tenant_id
           JOIN documents d ON d.id = v.document_id AND d.tenant_id = v.tenant_id
           WHERE d.deleted_at IS NULL
           UNION
           SELECT DISTINCT b.tenant_id AS tenant, b.sha256 AS sha, b.storage_kind AS kind,
                  'artifact' AS origin
           FROM document_blobs b
           JOIN document_artifacts a ON a.blob_id = b.id AND a.tenant_id = b.tenant_id
           JOIN documents d ON d.id = a.document_id AND d.tenant_id = a.tenant_id
           WHERE d.deleted_at IS NULL"""
    )
    from .backup import object_places
    from .storage import blob_rels, manifest_rels

    blobs: set[tuple[str, ...]] = set()
    for row in cur.fetchall():
        kind = row["kind"]
        # Intake keeps quarantine provenance on the row; once validated the
        # execution needs ``originals`` (the SQLite backup's rule too).
        if row["origin"] == "source" and (row["tenant"], row["sha"]) in promoted:
            kind = "originals"
        places = object_places(blob_rels, row["tenant"], kind, row["sha"])
        if places is not None:
            blobs.add(places)
    cur.execute(
        """SELECT v.tenant_id AS tenant, v.document_id AS doc, v.id AS ver FROM document_versions v
           JOIN documents d ON d.id = v.document_id AND d.tenant_id = v.tenant_id
           WHERE d.deleted_at IS NULL"""
    )
    manifests = {
        places for row in cur.fetchall()
        if (places := object_places(manifest_rels, row["tenant"], row["doc"], row["ver"])) is not None
    }
    reason = ("j.unresolved_reason AS unresolved_reason" if _has_job_column(cur, "unresolved_reason")
              else "'' AS unresolved_reason")
    cur.execute(
        f"""SELECT j.id AS id, j.tenant_id AS tenant, j.document_id AS doc, j.version_id AS ver,
                  j.published_attempt AS published_attempt, j.manifest_sha256 AS sha,
                  {reason}, j.updated_at AS updated_at
           FROM document_jobs j
           JOIN documents d ON d.id = j.document_id AND d.tenant_id = j.tenant_id
           WHERE j.state = 'ready' AND d.deleted_at IS NULL"""  # noqa: S608 - fixed columns
    )
    # Each ready version's manifest is required, and must be the bytes its
    # authoritative job -- its newest ready one -- recorded (recheck 3 and
    # 5). The ready inventory the backup records (recheck 4, D5): per
    # version, that digest ('' when its record is not whole), or why it is
    # settled as unresolved -- nothing of such a version is required, and the
    # dump carries the reason in its job's row (recheck 6, B2).
    ready = authoritative_digests(cur.fetchall(), keys=("tenant", "doc", "ver"), sha="sha")
    required_manifests: set[tuple[str, ...]] = set()
    recorded: dict[tuple[str, ...], str] = {}
    unresolved: set[tuple[str, ...]] = set()
    for (tenant, doc, ver), sha in sorted(ready.items()):
        places = object_places(manifest_rels, tenant, doc, ver)
        standing = inventory_standing(sha)
        if places is None or standing in (STANDING_UNRESOLVED, STANDING_CONTRADICTORY):
            if places is not None and standing == STANDING_UNRESOLVED:
                unresolved.add(places)
            continue
        required_manifests.add(places)
        if standing == STANDING_RECORDED:
            recorded[places] = sha
    return {"blobs": blobs, "manifests": manifests, "required_manifests": required_manifests,
            "recorded": recorded, "ready": ready, "unresolved_manifests": unresolved}


def _has_job_column(cur: Any, column: str) -> bool:
    """Whether ``document_jobs`` has *column* (a database an older build made
    may not, until this build's schema runs on it)."""
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'document_jobs' AND column_name = %s",
        (column,),
    )
    return bool(int(cur.fetchone()["n"]))


def _table_counts(cur: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in DOCUMENT_PG_TABLES:
        cur.execute("SELECT pg_catalog.to_regclass(%s) AS reg", (table,))
        if cur.fetchone()["reg"] is None:
            continue
        cur.execute(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608 - fixed allowlist
        counts[table] = int(cur.fetchone()["n"])
    return counts


def perform_pg_document_backup(
    *,
    dsn: str,
    storage_root: str | Path,
    dest_dir: str | Path,
    dump: Callable[..., Path] | None = None,
) -> dict[str, Any]:
    """Back up the Postgres document tables and their content as one point.

    Returns a report; ``ok`` is the backup's own verification. Never raises
    for an operational failure: the report says what failed.
    """
    import psycopg
    from psycopg.rows import dict_row

    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.migration.pg_bridge import dump_database

    dump = dump or dump_database
    root = Path(storage_root)
    backup_id = f"document-pg-{int(time.time())}-{uuid.uuid4().hex[:12]}"
    final = Path(dest_dir) / backup_id
    # Written under a partial name and renamed at the end (DOC-A6): a run that
    # failed before or while connecting left an empty folder named like a backup.
    out = Path(dest_dir) / f".{backup_id}.partial"
    started = time.monotonic()
    pin: Path | None = None
    try:
        out.mkdir(parents=True)
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT pg_export_snapshot() AS id, now() AS at, pg_current_wal_lsn()::text AS lsn")
                snapshot = cur.fetchone()
                refs = _snapshot_references(cur)
                counts = _table_counts(cur)
            needed = sorted(refs["blobs"] | refs["manifests"])
            # Pinned in every place an object can be: the copy is read from
            # whichever holds it.
            pin = _write_pin(root, backup_id, sorted({rel for places in needed for rel in places}))
            # The exporting transaction stays open while pg_dump imports it.
            dump_path = dump(
                dsn, out / _DUMP, tables=list(counts), snapshot=str(snapshot["id"])
            )
            conn.rollback()
        checksums: dict[str, str] = {_DUMP: _sha256_file(dump_path)}
        missing: list[str] = []
        damaged: list[str] = []
        left_out: list[str] = []
        held = held_paths(root, refs)
        for places in needed:
            rel = held[places]
            src = root / rel
            if not src.is_file():
                if places in refs["blobs"] or places in refs["required_manifests"]:
                    missing.append(rel)
                continue
            # A blob is recorded by the catalog's digest (its name), never by
            # a hash of the copy: a copy of an original already damaged on
            # disk verified, and retention removed the last good backup. A
            # ready version's manifest by the digest its ready job recorded:
            # a whole replacement is not it (recheck 3).
            digest, intact = copy_object(src, out / rel, rel)
            if not intact and places in refs["unresolved_manifests"] and places not in refs["blobs"]:
                # Settled as needing reprocessing, its parse is not required:
                # a damaged one is left out, never listed (recheck 7, B2).
                (out / rel).unlink(missing_ok=True)
                left_out.append(rel)
                continue
            recorded = refs["recorded"].get(places)
            checksums[rel] = blob_digest(rel) or recorded or digest
            if not intact or (recorded and digest != recorded):
                damaged.append(rel)
        if damaged:
            logger.error("[documents.backup_pg] %d stored document file(s) do not match their digest; "
                         "this backup is not verified and older backups are kept: %s",
                         len(damaged), ", ".join(damaged[:5]))
        say_left_out("documents.backup_pg", left_out)
        manifest = {
            "format": FORMAT,
            "backup_id": backup_id,
            "snapshot_at": snapshot["at"].isoformat(),
            "snapshot_lsn": snapshot["lsn"],
            "finished_at_epoch": time.time(),
            "duration_seconds": round(time.monotonic() - started, 3),
            "table_counts": counts,
            "required": sorted({held[places] for places in refs["blobs"] | refs["required_manifests"]}),
            "checksums": checksums,
            "missing_at_backup": missing,
            "damaged_at_backup": damaged,
            # Damaged parses of versions needing reprocessing, not carried.
            "left_out_damaged_unresolved": left_out,
            # The snapshot's ready versions and their recorded digests, bound
            # to the dump (recheck 4, D5): verification requires each one's
            # manifest, so a ready manifest dropped from the backup together
            # with its entries is found missing.
            "jobs_backend": "postgres",
            "ready_versions": _inventory_rows(refs["ready"]),
            "ready_count": len(refs["ready"]),
        }
        manifest["queue_inventory_sha256"] = _queue_inventory_digest(manifest, snapshot_entry=_DUMP)
        atomic_write_text(out / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        verification = verify_pg_document_backup(out)
        manifest["verification"] = for_the_record(verification)
        atomic_write_text(out / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        out.rename(final)
        out = final
        if verification.get("unrecorded"):
            logger.warning(
                "[documents.backup_pg] %d ready version(s) have no record of their published parse (an older "
                "build made them ready and the upgrade has not recorded them yet); this backup cannot prove "
                "it is complete, is not verified, and older backups are kept", len(verification["unrecorded"]))
        say_contradictory("documents.backup_pg", verification)
        logger.info(
            "[documents.backup_pg] %s: %d table(s), %d object(s), verified=%s",
            backup_id, len(counts), len(checksums) - 1, verification["ok"],
        )
        return {"ok": bool(verification["ok"]), "path": str(out), **manifest}
    except store_errors() as exc:  # a backup reports, never crashes its scheduler
        logger.warning("[documents.backup_pg] backup failed: %s", type(exc).__name__, exc_info=True)
        if out != final:
            discard_partial(out, "documents.backup_pg")
        return {"ok": False, "path": None, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    finally:
        if pin is not None:
            pin.unlink(missing_ok=True)


def _ready_problems(
    manifest: dict[str, Any], checksums: dict[str, Any],
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    """``(missing, corrupt, unrecorded, unresolved, contradictory)`` of the
    ready inventory a backup recorded (recheck 4, D5): each ready version's
    manifest must be required and checksummed in one of its places, by the
    digest its ready job recorded; a ready version with no record proves
    nothing complete. The list the backup kept of required objects is no
    longer trusted alone: a ready manifest removed with its required and
    checksum entries is found missing here. A version settled as unresolved
    requires nothing: it is carried in its job's row and stays unresolved
    (recheck 6, B2). One whose settlement contradicts itself requires
    nothing either, and leaves the backup unknown (recheck 7, R7-2)."""
    ready = manifest.get("ready_versions")
    if not isinstance(ready, list):
        return [], [], [], [], []
    required = {str(rel) for rel in manifest.get("required") or []}
    missing: list[str] = []
    corrupt: list[str] = []
    unrecorded: list[str] = []
    unresolved: list[str] = []
    contradictory: list[str] = []
    for (tenant, doc, ver), sha in _inventory_of(ready).items():
        places = object_places(manifest_rels, tenant, doc, ver)
        if places is None:
            continue
        standing = inventory_standing(sha)
        if standing == STANDING_UNRESOLVED:
            unresolved.append(f"{doc}/{ver}")
            continue
        if standing == STANDING_CONTRADICTORY:
            contradictory.append(f"{doc}/{ver}")
            continue
        rel = next((place for place in places if place in required and place in checksums), None)
        if rel is None:
            missing.append(places[0])
        elif standing != STANDING_RECORDED:
            unrecorded.append(f"{doc}/{ver}")
        elif checksums[rel] != sha:
            corrupt.append(rel)
    return missing, corrupt, unrecorded, unresolved, contradictory


def verify_pg_document_backup(backup_dir: str | Path) -> dict[str, Any]:
    """Every required object present, every checksum matching, a real dump,
    and the ready inventory bound to the dump with each ready version's
    recorded manifest held (recheck 4, D5). A backup an older build wrote,
    without the inventory, fails closed (``older_format``).

    Judged apart, as the SQLite backup's (recheck 5): ``usable`` -- the dump
    and every file it recorded there and intact by its own checksum --
    and ``ok`` -- usable and proven complete; ``unreadable`` -- what could not
    be read (the backup's standing is then unknown, never "failed");
    ``recorded_ok`` -- what the run that wrote it recorded of itself."""
    out = Path(backup_dir).resolve()
    problems: list[str] = []
    manifest, why = read_backup_manifest(out)
    if manifest is None:
        return {"ok": False, "usable": False, "problems": ["manifest_unreadable", str(why)],
                "missing": [], "corrupt": [], "unrecorded": [], "unresolved": [], "contradictory": [],
                "unreadable": ["manifest.json"], "recorded_ok": None, "older_format": False}
    if manifest.get("format") != FORMAT:
        problems.append("unknown_format")
    checksums = manifest.get("checksums") or {}
    if not isinstance(checksums, dict):
        checksums = {}
        problems.append("invalid_checksum_inventory")
    if _DUMP not in checksums:
        problems.append("dump_not_checksummed")
    required = manifest.get("required") if isinstance(manifest.get("required"), list) else []
    missing = [rel for rel in required if rel not in checksums]
    missing += list(manifest.get("missing_at_backup") or [])
    corrupt: list[str] = []
    unrecorded: list[str] = []
    unresolved: list[str] = []
    contradictory: list[str] = []
    try:
        problems += _inventory_problems(manifest, snapshot_entry=_DUMP, backend_required="postgres")
        lost, wrong, unrecorded, unresolved, contradictory = _ready_problems(manifest, checksums)
    except (TypeError, ValueError):
        problems.append("queue_inventory_mismatch")
    else:
        missing += lost
        corrupt += wrong
    if unrecorded:
        problems.append("unrecorded_publication")
    if contradictory:
        problems.append("contradictory_settlement")
    # The bytes it recorded, and the stored-object rule on them, by the one
    # rule of both formats (``backup.check_held_files``): damaged when copied,
    # recorded by a digest other than the catalog's, or not its own bytes.
    held = check_held_files(out, checksums, [str(rel) for rel in manifest.get("damaged_at_backup") or []])
    problems += held["problems"]
    missing += held["missing"]
    corrupt += [rel for rel in held["corrupt"] if rel not in corrupt]
    unreadable = list(held["unreadable"])
    damaged_files = list(held["damaged"])
    dump = out / _DUMP
    if _DUMP in checksums and _DUMP not in damaged_files and _DUMP not in unreadable:
        try:
            with dump.open("rb") as handle:
                if handle.read(5) != b"PGDMP":
                    problems.append("dump_not_custom_format")
                    damaged_files.append(_DUMP)
        except OSError:
            unreadable.append(_DUMP)
    problems = list(dict.fromkeys(problems))
    usable = (not unreadable and not damaged_files and _DUMP in checksums
              and "invalid_checksum_inventory" not in problems and "unknown_format" not in problems)
    return {
        "ok": usable and not problems and not missing and not corrupt,
        "usable": usable,
        "problems": problems,
        "missing": sorted(set(missing))[:50],
        "corrupt": corrupt[:50],
        "unrecorded": sorted(set(unrecorded))[:50],
        # Settled as needing reprocessing: carried, kept unresolved by a restore.
        "unresolved": sorted(set(unresolved))[:50],
        # A settlement that contradicts itself: unknown to retention (recheck 7, R7-2).
        "contradictory": sorted(set(contradictory))[:50],
        "unreadable": sorted(set(unreadable))[:50],
        "recorded_ok": _recorded_ok(manifest),
        # Written by a build before the ready inventory (none of its fields).
        "older_format": not any(field in manifest for field in INVENTORY_FIELDS),
        # In full, for retention alone (recheck 8, R8-1 and R8-2).
        **_retention_sets(unresolved, checksums),
    }


#: What a restore takes only when the operator asks
#: (``accept_unproven_inventory``), and only from a backup whose every file
#: verifies: one an older build wrote, with NONE of the inventory fields --
#: the only problems such a backup has.
_LEGACY_ONLY = frozenset({"backend_marker_missing", "queue_inventory_missing"})


def _unproven_only(verification: dict[str, Any]) -> bool:
    """Whether a backup fails only because an older build wrote it, before
    the ready inventory (recheck 5 A6, as first specified): every file it
    holds verified, nothing missing, damaged or unreadable, NONE of the
    inventory fields, and no problem but their absence. A current backup
    with any problem is never one -- a ready version with no record among
    them (recheck 6, B2: restoring one made a disputed parse readable; a
    version settled as unresolved is carried in its job's row and needs no
    opt-in)."""
    problems = set(verification.get("problems") or [])
    if (verification.get("missing") or verification.get("corrupt") or verification.get("unreadable")
            or not verification.get("usable") or not problems):
        return False
    return bool(verification.get("older_format")) and problems <= _LEGACY_ONLY


# ── restore ────────────────────────────────────────────────────────────────


def restore_pg_document_backup(
    backup_dir: str | Path,
    *,
    target_dsn: str,
    storage_root: str | Path,
    restore: Callable[..., int] | None = None,
    replace_document_tables: bool = False,
    accept_unproven_inventory: bool = False,
) -> dict[str, Any]:
    """Restore into an EMPTY database and storage root; raise on any failure.

    Refuses a non-empty target: a restore never merges into live data.

    ``accept_unproven_inventory``: the operator's choice to restore a backup
    whose files all verify but which cannot prove it holds every ready
    version -- only an older build's, with NONE of the inventory fields
    (:func:`_unproven_only`; recheck 5 A6, recheck 6 B2). Never a backup
    with a missing, damaged or unreadable file, and never a current backup
    with any problem.

    After every restore the restored ready versions are checked against the
    files put back and against the backup's inventory
    (:func:`_restored_ready_mismatch`): a mismatch is a failure (raised),
    never a success (recheck 5, A6) -- a version settled as unresolved in
    the backup must be so in the restored database (recheck 6, B2).

    ``replace_document_tables`` (DOC-A10, 2026-10-13) is the drilled order for
    restoring BOTH Postgres backups into one database: the whole-database dump
    (``pg_shared``) first -- it brings Kazma's other tables, and document
    tables older than this backup's content -- then this restore, which drops
    those document tables in one transaction and puts its own copy in. Only
    after the backup has verified and the storage root was found empty, so a
    live store (whose root is never empty) is never touched.
    """
    import psycopg
    from psycopg.rows import dict_row

    from kazma_core.migration.pg_bridge import restore_database

    restore = restore or restore_database
    source = Path(backup_dir)
    verification = verify_pg_document_backup(source)
    if not verification["ok"]:
        if not (accept_unproven_inventory and _unproven_only(verification)):
            raise RuntimeError(f"document backup failed verification: {verification}")
        logger.warning("[documents.backup_pg] restoring a backup that cannot prove it holds every ready "
                       "version (%s), as asked", ", ".join(verification["problems"]))
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    root = Path(storage_root)
    if root.exists() and any(root.iterdir()):
        raise RuntimeError("restore target storage root is not empty")
    replaced: list[str] = []
    if replace_document_tables:
        with psycopg.connect(target_dsn, row_factory=dict_row) as conn:
            cur = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)",
                (list(DOCUMENT_PG_TABLES),),
            )
            replaced = sorted(row["table_name"] for row in cur.fetchall())
            if replaced:
                # Names come from DOCUMENT_PG_TABLES (a constant), never input.
                conn.execute("DROP TABLE IF EXISTS " + ", ".join(replaced) + " CASCADE")  # noqa: S608
            conn.commit()
        logger.info("[documents.backup_pg] replaced %d older document table(s) before the restore", len(replaced))
    with psycopg.connect(target_dsn, row_factory=dict_row) as conn:
        cur = conn.execute(
            "SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ANY(%s)",
            (list(DOCUMENT_PG_TABLES),),
        )
        if int(cur.fetchone()["n"]):
            raise RuntimeError("restore target database already has document tables")
    timings: dict[str, float] = {}
    started = time.monotonic()
    root_existed = root.exists()
    restored = False
    try:
        restore(source / _DUMP, target_dsn, strict=True)
        timings["database_seconds"] = round(time.monotonic() - started, 3)
        files_started = time.monotonic()
        root.mkdir(parents=True, exist_ok=True)
        for rel, expected in manifest["checksums"].items():
            if rel == _DUMP:
                continue
            # Checked as it is put back, against the digest the backup verified
            # and by the stored-object rule (``backup._object_damage``).
            digest, intact = copy_object(source / rel, root / rel, rel, keep_damaged=False)
            if digest != expected or not intact:
                raise RuntimeError(f"restored document file does not match its digest: {rel}")
        timings["files_seconds"] = round(time.monotonic() - files_started, 3)
        with psycopg.connect(target_dsn, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                restored_counts = _table_counts(cur)
                if restored_counts != manifest["table_counts"]:
                    raise RuntimeError(
                        f"restored row counts differ from the snapshot: {restored_counts} != {manifest['table_counts']}"
                    )
                # The source process is gone for good: its leases end now, and its
                # unfinished intakes are rolled back by the recovery at start.
                active = ",".join(f"'{state}'" for state in _ACTIVE_STATES)
                cur.execute(
                    f"UPDATE document_jobs SET lease_expires_at = now() - interval '1 second' "  # noqa: S608
                    f"WHERE lease_owner IS NOT NULL AND state IN ({active})"
                )
                leases = cur.rowcount
                reservations = 0
                cur.execute("SELECT to_regclass('document_intake_reservations') AS reg")
                if cur.fetchone()["reg"] is not None:
                    cur.execute(
                        "UPDATE document_intake_reservations SET owner = %s WHERE active = 1",
                        (json.dumps({"restored": manifest["backup_id"]}, sort_keys=True),),
                    )
                    reservations = cur.rowcount
                reindex: list[dict[str, str]] = []
                if "document_chunks" in restored_counts:
                    cur.execute("SELECT DISTINCT tenant_id, document_id, version_id FROM document_chunks")
                    reindex = [{k: str(v) for k, v in row.items()} for row in cur.fetchall()]
            conn.commit()
        inventory = (_inventory_of(manifest["ready_versions"]) if isinstance(manifest.get("ready_versions"), list)
                     else None)
        mismatch = _restored_ready_mismatch(target_dsn, root, inventory=inventory)
        if mismatch:
            raise RuntimeError(
                f"restored ready versions do not match the files put back ({len(mismatch)}): "
                f"{', '.join(mismatch[:5])}; the restore is not complete")
        restored = True
    finally:
        if not restored:
            # Nothing half-restored is left looking restored (recheck 8, the
            # failure matrix): the target was empty, so what is there now is
            # this restore's own -- taken out again, and the restore can be
            # run again into the same target. The restore's own error is the
            # one raised.
            _undo_restore(target_dsn, root, root_existed=root_existed)
    timings["total_seconds"] = round(time.monotonic() - started, 3)
    return {
        "ok": True,
        "backup_id": manifest["backup_id"],
        "snapshot_at": manifest["snapshot_at"],
        "table_counts": restored_counts,
        "expired_leases": leases,
        "restored_reservations": reservations,
        "reindex_required": reindex,
        "replaced_document_tables": replaced,
        "timings": timings,
    }


def _undo_restore(target_dsn: str, root: Path, *, root_existed: bool) -> None:
    """Take out what a failed restore put into its EMPTY targets: the
    document tables it made (there were none: the restore refuses a
    database that has them) and every file under the storage root (empty,
    or not there, before). Said; a failure to undo is said too, never
    raised over the restore's own error."""
    import psycopg

    from kazma_core.db.pg_helpers import store_errors

    try:
        with psycopg.connect(target_dsn) as conn:
            present = [row[0] for row in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)", (list(DOCUMENT_PG_TABLES),)).fetchall()]
            if present:
                # Names come from DOCUMENT_PG_TABLES (a constant), never input.
                conn.execute("DROP TABLE IF EXISTS " + ", ".join(present) + " CASCADE")  # noqa: S608
            conn.commit()
    except store_errors():  # said; the restore's own error is the one raised
        logger.error("[documents.backup_pg] a failed restore's document tables could not be taken out of the "
                     "target database; drop them before restoring again", exc_info=True)
    try:
        if root.exists():
            for entry in list(root.iterdir()):
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            if not root_existed and not any(root.iterdir()):
                root.rmdir()
        left = root.exists() and any(root.iterdir())
    except OSError:
        left = True
    if left:
        logger.error("[documents.backup_pg] a failed restore's files could not all be taken out of %s; empty it "
                     "before restoring again", root)
    else:
        logger.warning("[documents.backup_pg] the restore failed; its target database and storage root were left "
                       "empty again")


def _restored_ready_mismatch(
    target_dsn: str, root: Path, *, inventory: dict[tuple[str, str, str], str] | None = None,
) -> list[str]:
    """``document/version`` of each restored ready version whose files were
    not put back (recheck 5, A6): its authoritative (newest) ready job's
    recorded parse must be in place, or staged at its recorded attempt; one
    with no whole record must have a parse in place or staged by that job;
    one settled as unresolved needs none (it is never published). Read from
    the restored database, so a ready job the backup's inventory did not
    name is checked too.

    With the backup's *inventory* (a current backup's ready versions), each
    restored version must stand as it did there -- the same recorded digest,
    or settled as unresolved for the same reason -- and none may be missing
    or added (recheck 6, B2: a version that was unresolved before the backup
    stays unresolved after the restore)."""
    import psycopg
    from psycopg.rows import dict_row

    from .jobs import UNRESOLVED, publication_of
    from .storage import ContentAddressedStorage, manifest_rels

    with psycopg.connect(target_dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            columns = ("j.published_attempt AS published_attempt, j.manifest_sha256 AS sha"
                       if _has_job_column(cur, "manifest_sha256") else "NULL AS published_attempt, '' AS sha")
            reason = ("j.unresolved_reason AS unresolved_reason" if _has_job_column(cur, "unresolved_reason")
                      else "'' AS unresolved_reason")
            cur.execute(
                f"""SELECT j.id AS id, j.tenant_id AS tenant, j.document_id AS doc, j.version_id AS ver,
                          j.updated_at AS updated_at, {columns}, {reason}
                   FROM document_jobs j
                   JOIN documents d ON d.id = j.document_id AND d.tenant_id = j.tenant_id
                   WHERE j.state = 'ready' AND d.deleted_at IS NULL"""  # noqa: S608 - fixed columns
            )
            rows = cur.fetchall()
        conn.rollback()
    newest = newest_ready(rows, keys=("tenant", "doc", "ver"))
    store = ContentAddressedStorage(root)
    mismatch: list[str] = []
    if inventory is not None:
        restored = authoritative_digests(rows, keys=("tenant", "doc", "ver"), sha="sha")
        for tenant, doc, ver in sorted(set(restored) | set(inventory)):
            if restored.get((tenant, doc, ver)) != inventory.get((tenant, doc, ver)):
                mismatch.append(f"{doc}/{ver}")
    for (tenant, doc, ver), row in sorted(newest.items()):
        space = store.for_space(tenant)
        try:
            record, state = publication_of(row.get("published_attempt"), row.get("sha"), row.get("unresolved_reason"))
            if state == UNRESOLVED:
                continue  # never published: nothing of it is required
            places = [root / rel for rel in manifest_rels(tenant, doc, ver)]
            staged = [path for job, n, path in space.staged_manifests(document_id=doc, version_id=ver)
                      if job == str(row.get("id")) and (record is None or n == record.attempt)]
            if record is not None:
                held = any(record.holds(path.read_bytes()) for path in [*places, *staged] if path.is_file())
            else:
                held = any(path.is_file() for path in [*places, *staged])
        except (OSError, ValueError):
            held = False
        if not held:
            mismatch.append(f"{doc}/{ver}")
    return list(dict.fromkeys(mismatch))
