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

import errno
import hashlib
import json
import logging
import os
import shutil
import stat
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from kazma_core.atomic_files import atomic_write_text
from kazma_core.workspace.real_paths import checked_child

from .backup import (
    INVENTORY_FIELDS,
    _remove_proofs_last,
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
    begin_partial,
    check_held_files,
    copy_object,
    discard_partial,
    finish_partial,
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
    "RestoreTargetBusy",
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
    made = False
    try:
        begin_partial(out)  # this run's own, marked (the leftover sweep's proof)
        made = True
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
            digest, intact = copy_object(src, out / rel, rel, roots=(root, out))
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
        out = finish_partial(out, final)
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
        if made and out != final:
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

    Ownership first (recheck 9, R9-1): both targets are claimed before they
    are checked empty and held until the restore is done or undone
    (:class:`_Claim`) -- the database by an advisory lock, the storage root
    by an OS lock beside it -- and a target another restore holds is refused
    (:class:`RestoreTargetBusy`) with nothing changed. A storage root that
    cannot be read is refused, never taken for absent. The files go into a
    folder of this run's own inside the root and are published, last, only
    while nothing else is in it; the database is restored without dropping
    anything (``pg_bridge.restore_database(clean=False)``: a table already
    there fails the restore, which then changes nothing). What the run made
    is journalled beside the root as it is made (:class:`_Journal`), and a
    failure undoes exactly that (:func:`_undo`): the tables this run created,
    by name and identity, and the files it wrote. What it cannot prove it
    made is kept and said, for recovery by hand; the restore's own error is
    the one raised, with what the undo did as its note. A restore that died
    is undone by the next restore of the same root, from its journal.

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
    with _Claim(target_dsn, Path(storage_root)) as claim:
        try:
            return _restore_owned(claim, source, manifest, restore, replace_document_tables=replace_document_tables)
        except RuntimeError as exc:
            if claim.recovered:
                exc.add_note("before this, an earlier restore into this target that did not finish was taken "
                             f"out ({claim.recovered})")
            raise


class RestoreTargetBusy(RuntimeError):
    """Another restore holds the target: nothing was changed."""


#: The advisory lock a restore holds in its target database, from before it
#: looks at the database until it is done or undone (recheck 9, R9-1).
_RESTORE_LOCK = "kazma.documents.restore"
#: The folder inside the target root a restore writes the files into, and
#: the mark naming its run in it: published from there only when whole.
_STAGING = ".kazma-restore-"
_STAGING_MARK = ".kazma-restore-run"
#: Every document table this run's database holds, with its identity.
_TABLE_OIDS = (
    "SELECT c.relname AS name, c.oid::bigint AS oid FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname = ANY(%s)"
)


def _root_lock(root: Path) -> Path:
    """The OS lock of one storage root's restores: beside it, never in it."""
    return root.parent / f".{root.name}.restore-lock"


def _root_journal(root: Path) -> Path:
    """What a restore of *root* made, as it made it (:class:`_Journal`)."""
    return root.parent / f".{root.name}.restore-journal.json"


def _root_state(root: Path) -> str:
    """``absent``, ``empty`` or ``occupied``; raises when the root cannot be
    read -- unreadable is never absent (recheck 9, R9-1: a lookup that
    answered "absent" of a root that held files sent the failed restore's
    cleanup through them)."""
    try:
        os.lstat(root)
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        raise RuntimeError(f"the restore target storage root cannot be read ({type(exc).__name__}); "
                           "nothing was changed") from exc
    try:
        if not stat.S_ISDIR(os.stat(root).st_mode):
            raise RuntimeError("the restore target storage root is not a folder; nothing was changed")
        with os.scandir(root) as entries:
            for _entry in entries:
                return "occupied"
    except OSError as exc:
        raise RuntimeError(f"the restore target storage root cannot be read ({type(exc).__name__}); "
                           "nothing was changed") from exc
    return "empty"


def _database_identity(dsn: str) -> dict[str, Any]:
    """Which database *dsn* reaches: its name, its OID and the server's port
    -- the journal's tables are dropped only in the database that made them."""
    import psycopg
    from psycopg.rows import dict_row

    from kazma_core.db.availability import restore_database_identity

    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        return restore_database_identity(conn)


def _document_tables(target: str | _Claim) -> dict[str, int]:
    """Read identities on the original lock session when establishing ownership."""
    import psycopg
    from psycopg.rows import dict_row

    if isinstance(target, _Claim):
        try:
            rows = target._conn.execute(_TABLE_OIDS, (list(DOCUMENT_PG_TABLES),)).fetchall()
        except psycopg.Error as exc:
            if not target.holds_database():
                raise RuntimeError("the restore lost its hold on the target database "
                                   "while reading table identities") from exc
            raise
    else:
        with psycopg.connect(target, row_factory=dict_row) as conn:
            rows = conn.execute(_TABLE_OIDS, (list(DOCUMENT_PG_TABLES),)).fetchall()
            conn.rollback()
    return {str(row["name"]): int(row["oid"]) for row in rows}


def _own_tables(claim: _Claim, manifest: dict[str, Any]) -> dict[str, int]:
    """The tables a database restore that committed made: each its dump
    holds, by identity. It made them in one transaction in a database that
    had none (checked under the restore's lock), and it drops nothing
    (``clean=False``): a table there before fails it, changing nothing."""
    return {name: oid for name, oid in _document_tables(claim).items() if name in manifest["table_counts"]}


def _drop_own_tables(claim: _Claim, made: dict[str, int]) -> list[str]:
    """Drop the tables of *made* (``{table: oid}``) still there as made --
    the same name AND the same identity, rechecked under an exclusive lock
    in the dropping transaction; nothing that depends on them from outside
    is dropped with them (no CASCADE: such a drop fails, and is said).
    Returns the tables of *made* left that are not the ones it made."""
    with claim.transaction() as conn:
        present = {str(r["name"]): int(r["oid"]) for r in conn.execute(_TABLE_OIDS, (list(made),)).fetchall()}
        ours = sorted(name for name, oid in made.items() if present.get(name) == oid)
        if ours:
            # Names come from DOCUMENT_PG_TABLES (a constant), never input.
            conn.execute("LOCK TABLE " + ", ".join(ours) + " IN ACCESS EXCLUSIVE MODE")  # noqa: S608
            again = {str(r["name"]): int(r["oid"]) for r in conn.execute(_TABLE_OIDS, (ours,)).fetchall()}
            ours = [name for name in ours if again.get(name) == made[name]]
            if ours:
                conn.execute("DROP TABLE " + ", ".join(ours))  # noqa: S608
    return sorted(name for name in made if name in present and name not in ours)


class _Claim:
    """Both targets of one restore, owned from before they are looked at
    until the restore is done or undone (recheck 9, R9-1: the cleanup of a
    failed restore inferred from its earlier emptiness check that what it
    found was its own, and removed another restore's finished output).

    The storage root: an OS lock on a file beside it
    (``runtime_writer.lock_open_file``), so a second restore of the root --
    another process, or another call in this one -- is refused; the OS
    drops it if this process dies. The database: a session advisory lock
    held on a connection of its own. Then what an earlier restore of the
    root that died left is undone from its journal (:func:`_undo`) -- what it
    cannot prove it made is refused, for recovery by hand."""

    def __init__(self, dsn: str, root: Path) -> None:
        self.dsn = dsn
        self.root = root
        self.journal = _Journal(_root_journal(root))
        self.identity: dict[str, Any] = {}
        #: What the undo of an earlier unfinished restore took out before
        #: this one went on, or "" (said on any refusal after it).
        self.recovered = ""
        self._stream: Any = None
        self._conn: Any = None

    def __enter__(self) -> _Claim:
        from kazma_core.db.availability import restore_database_identity

        held = False
        try:
            self._take_root()
            self._take_database()
            self.identity = restore_database_identity(self._conn)
            # A root that cannot be read is refused before anything of an
            # earlier restore is undone in it (recheck 10, R10-3): the
            # refusal's "nothing was changed" stays true.
            _root_state(self.root)
            earlier = self.journal.read()
            if earlier is not None:
                _recover(self, earlier)
            held = True
        finally:
            if not held:
                self._release()
        return self

    def __exit__(self, *_exc: Any) -> bool:
        self._release()
        return False

    def _take_root(self) -> None:
        from kazma_core.runtime_writer import lock_open_file

        self.root.parent.mkdir(parents=True, exist_ok=True)
        stream = _root_lock(self.root).open("a+b")
        try:
            lock_open_file(stream)
        except OSError as exc:
            stream.close()
            raise RestoreTargetBusy(f"another restore holds the target storage root {self.root.name}; "
                                    "nothing was changed") from exc
        self._stream = stream

    def _take_database(self) -> None:
        self._conn = _lock_database(self.dsn)

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """Run a target change on the advisory lock's session through commit.

        The session is in autocommit mode between transactions. Never open
        another connection on failure, including during undo and recovery.
        """
        import psycopg

        conn = self._conn
        try:
            conn.execute("BEGIN")
            committed = False
            try:
                yield conn
                conn.commit()
                committed = True
            finally:
                if not committed and not conn.closed:
                    try:
                        conn.rollback()
                    except psycopg.Error:
                        conn.close()
                        logger.warning("[documents.backup_pg] restore transaction rollback failed", exc_info=True)
        except psycopg.Error as exc:
            if conn.closed:
                raise RuntimeError("the restore lost its hold on the target database") from exc
            raise

    def holds_database(self) -> bool:
        """Whether this restore still holds the database's lock: its
        session is still there (a lock held by a session that ended is not)."""
        from kazma_core.db.pg_helpers import store_errors

        try:
            self._conn.execute("SELECT pg_catalog.pg_backend_pid() AS pid").fetchone()
        except store_errors():  # a session that fails holds no lock
            logger.warning("[documents.backup_pg] the restore's hold on its target database was lost",
                           exc_info=True)
            return False
        return True

    def _release(self) -> None:
        from kazma_core.db.pg_helpers import store_errors

        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()  # the session's advisory lock ends with it
            except store_errors():  # a session already gone holds nothing
                logger.warning("[documents.backup_pg] the restore's database session did not close cleanly",
                               exc_info=True)
        stream, self._stream = self._stream, None
        if stream is not None:
            from kazma_core.runtime_writer import unlock_open_file

            try:
                unlock_open_file(stream)
            except OSError:
                logger.warning("[documents.backup_pg] the storage root's restore lock was not released; "
                               "closing its file releases it", exc_info=True)
            try:
                stream.close()
            except OSError:
                # Said, never raised: the restore itself is done or undone,
                # and the lock ends with this process at the latest.
                logger.warning("[documents.backup_pg] the storage root's restore lock file did not close cleanly",
                               exc_info=True)


def _lock_database(dsn: str) -> Any:
    """A connection of its own holding the target database's restore lock
    (a session advisory lock: it ends with the session); refused when
    another restore holds it."""
    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
    locked = False
    try:
        row = conn.execute(
            "SELECT pg_catalog.pg_try_advisory_lock(pg_catalog.hashtextextended(%s, 0::bigint)) AS locked",
            (_RESTORE_LOCK,),
        ).fetchone()
        if not row["locked"]:
            raise RestoreTargetBusy("another restore holds the target database; nothing was changed")
        locked = True
    finally:
        if not locked:
            conn.close()
    return conn


class _Journal:
    """What one restore of a storage root made, written beside the root as
    it makes it, so a restore that died is undone by the next one
    (:func:`_recover`). A record: ``run``, ``database`` (its identity),
    ``root_made``, ``staging`` (the folder in the root), ``phase``
    (``staging``, ``restoring`` -- the database restore may have run --,
    ``restored``, ``publishing``, ``done``), ``dumped`` (the tables its dump
    holds), ``tables`` (``{table: oid}`` this run created, read once its
    restore committed), ``tables_locked`` (read under the original lock,
    absent from older journals whose identities are unproven), ``files`` (``{rel:
    [digest, device, file id, size]}`` of every file it wrote, recorded
    before any moved), ``moving`` (the entry whose move has started and not
    finished) and ``published`` (the entries moved in)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> dict[str, Any] | None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise RuntimeError(f"an earlier restore's journal cannot be read ({type(exc).__name__}): "
                               f"{self.path.name}; nothing was changed") from exc
        try:
            record = json.loads(text)
        except ValueError:
            record = None
        if not isinstance(record, dict) or not isinstance(record.get("run"), str):
            raise RuntimeError(f"an earlier restore's journal is not whole: {self.path.name}; what that restore "
                               "made is not known -- empty the target by hand, then remove it")
        return record

    def write(self, record: dict[str, Any]) -> None:
        atomic_write_text(self.path, json.dumps(record, sort_keys=True))

    def remove(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            # What it records is undone (or done): the next restore finds
            # nothing of it to undo, and removes it.
            logger.warning("[documents.backup_pg] a restore's journal could not be removed: %s", self.path.name,
                           exc_info=True)


def _recover(claim: _Claim, earlier: dict[str, Any]) -> None:
    """Undo what an earlier restore of this root that did not finish made
    (its journal: this restore holds the root's lock, so that one is not
    running). One that finished needs nothing. Raises -- nothing changed by
    this restore -- when what it made cannot all be taken out."""
    if earlier.get("phase") == "done":
        claim.journal.remove()
        return
    outcome = _undo(claim, earlier)
    if not outcome.clean:
        raise RuntimeError("an earlier restore into this target did not finish, and what it made could not all "
                           f"be taken out ({outcome}); see {claim.journal.path.name} and recover by hand")
    logger.warning("[documents.backup_pg] an earlier restore into this target did not finish; what it made was "
                   "taken out (%s)", outcome)
    claim.recovered = str(outcome)
    claim.journal.remove()


def _restore_owned(
    claim: _Claim, source: Path, manifest: dict[str, Any], restore: Callable[..., int], *,
    replace_document_tables: bool,
) -> dict[str, Any]:
    """The restore, both targets owned (:class:`_Claim`)."""
    import psycopg
    from psycopg.rows import dict_row

    from kazma_core.migration.pg_bridge import PgBridgeError

    root, dsn = claim.root, claim.dsn
    state = _root_state(root)
    if state == "occupied":
        raise RuntimeError("restore target storage root is not empty")
    replaced: list[str] = []
    if replace_document_tables:
        with claim.transaction() as conn:
            cur = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)",
                (list(DOCUMENT_PG_TABLES),),
            )
            replaced = sorted(row["table_name"] for row in cur.fetchall())
            if replaced:
                # Names come from DOCUMENT_PG_TABLES (a constant), never input.
                conn.execute("DROP TABLE IF EXISTS " + ", ".join(replaced) + " CASCADE")  # noqa: S608
        logger.info("[documents.backup_pg] replaced %d older document table(s) before the restore", len(replaced))
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        cur = conn.execute(
            "SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ANY(%s)",
            (list(DOCUMENT_PG_TABLES),),
        )
        if int(cur.fetchone()["n"]):
            raise RuntimeError("restore target database already has document tables")
    run = uuid.uuid4().hex[:12]
    record: dict[str, Any] = {
        "run": run, "backup_id": manifest["backup_id"], "database": claim.identity,
        "root_made": state == "absent", "staging": f"{_STAGING}{run}", "phase": "staging",
        "dumped": sorted(manifest["table_counts"]), "tables": {}, "files": {}, "moving": None, "published": [],
    }
    timings: dict[str, float] = {}
    started = time.monotonic()
    done = False
    try:
        claim.journal.write(record)  # before anything is made
        staging = _make_staging(root, record)
        files_started = time.monotonic()
        rels = [rel for rel in manifest["checksums"] if rel != _DUMP]
        for rel in rels:
            # Checked as it is put back, against the digest the backup verified
            # and by the stored-object rule (``backup._object_damage``).
            digest, intact = copy_object(source / rel, staging / rel, rel, keep_damaged=False,
                                         roots=(source, staging))
            if digest != manifest["checksums"][rel] or not intact:
                raise RuntimeError(f"restored document file does not match its digest: {rel}")
        timings["files_seconds"] = round(time.monotonic() - files_started, 3)
        record["phase"] = "restoring"
        claim.journal.write(record)
        database_started = time.monotonic()
        try:
            restore(source / _DUMP, dsn, strict=True, clean=False)
        except PgBridgeError as exc:
            if exc.restored:
                # The restore said its transaction committed before it failed
                # (``pg_bridge.restore_database``): the tables are this run's.
                record["phase"] = "restored"
            raise
        # Committed: the dump's tables in the target are this run's (it
        # drops nothing, and the target had none under the lock). Known in
        # this process at once; their identities are read, and journalled.
        record["phase"] = "restored"
        tables = _own_tables(claim, manifest)
        if not claim.holds_database():
            raise RuntimeError("the restore lost its hold on the target database while reading table identities")
        if tables.keys() != manifest["table_counts"].keys():
            raise RuntimeError("could not identify every restored document table")
        record.update(tables=tables, tables_locked=True)
        claim.journal.write(record)
        timings["database_seconds"] = round(time.monotonic() - database_started, 3)
        with claim.transaction() as conn:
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
        inventory = (_inventory_of(manifest["ready_versions"]) if isinstance(manifest.get("ready_versions"), list)
                     else None)
        # Against the files as they will be published: the run's own folder.
        mismatch = _restored_ready_mismatch(dsn, staging, inventory=inventory)
        if mismatch:
            raise RuntimeError(
                f"restored ready versions do not match the files put back ({len(mismatch)}): "
                f"{', '.join(mismatch[:5])}; the restore is not complete")
        if not claim.holds_database():
            raise RuntimeError("the restore lost its hold on the target database before publishing its files")
        _publish(claim, staging, record, {rel: manifest["checksums"][rel] for rel in rels})
        # Done only once said durably: a record that says so before then,
        # kept by a failed undo, would let the next restore skip that undo.
        claim.journal.write({**record, "phase": "done"})
        done = True
    finally:
        if done:
            claim.journal.remove()
        else:
            _undo_failed(claim, record, sys.exception())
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


def _make_staging(root: Path, record: dict[str, Any]) -> Path:
    """The run's own folder in the root (made here, never one that was
    there), with the run's mark in it; the root too when it was absent."""
    if record["root_made"]:
        try:
            root.mkdir()  # never one that is there: a lookup that missed it is caught here
        except FileExistsError as exc:
            record["root_made"] = False
            raise RuntimeError("the restore target storage root appeared after it was found absent; "
                               "nothing was put in it") from exc
    staging = root / record["staging"]
    staging.mkdir()
    atomic_write_text(staging / _STAGING_MARK, record["run"])
    return staging


def _there(path: Path) -> bool:
    """Whether anything is at *path*; raises when that cannot be told --
    unreadable is never absent (``os.path.lexists`` answered False for a
    lookup that failed, and an undo passed over its own folder)."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _move_whole(src: Path, dst: Path) -> None:
    """Move *src* to *dst*, which must not exist: never over anything there."""
    if _there(dst):
        raise FileExistsError(errno.EEXIST, "the target holds this already", str(dst))
    if src.is_dir() or os.name == "nt":
        # Windows never renames over an existing name; elsewhere a folder
        # renames only over an empty one, which holds nothing.
        os.rename(src, dst)
    else:
        os.link(src, dst)  # never over a file there
        os.unlink(src)


def _identity(path: Path) -> list[int]:
    """``[device, file id, size]`` of the file at *path* -- the same after a
    rename on the same volume, another file's after a replacement."""
    info = os.lstat(path)
    return [int(info.st_dev), int(info.st_ino), int(info.st_size)]


def _publish(claim: _Claim, staging: Path, record: dict[str, Any], checksums: dict[str, str]) -> None:
    """Move the run's files from its folder into the root -- only while the
    root holds nothing else, never over anything there -- then remove the
    run's folder.

    Before anything moves, the journal records each file the run wrote,
    with its digest and its identity in the run's folder (recheck 10,
    R10-1): an undo removes a file only when the one at that name is that
    very file, unchanged. Each entry's move is journalled as intended
    before it starts (``moving``) and as done after (``published``); a move
    that failed, or never happened, leaves what is at its destination --
    another writer's -- alone."""
    others = sorted(entry.name for entry in claim.root.iterdir() if entry.name != staging.name)
    if others:
        raise RuntimeError(f"the restore target storage root is no longer empty ({', '.join(others[:3])}); "
                           "nothing was published into it")
    record["phase"] = "publishing"
    record["files"] = {rel: [digest, *_identity(staging / rel)] for rel, digest in checksums.items()}
    claim.journal.write(record)
    for entry in sorted(staging.iterdir(), key=lambda p: p.name):
        if entry.name == _STAGING_MARK:
            continue
        record["moving"] = entry.name
        claim.journal.write(record)
        _move_whole(entry, claim.root / entry.name)
        record["published"].append(entry.name)
        record["moving"] = None
        claim.journal.write(record)
    (staging / _STAGING_MARK).unlink()
    staging.rmdir()


def _undo_failed(claim: _Claim, record: dict[str, Any], error: BaseException | None) -> None:
    """A restore failed: undo what it made (:func:`_undo`), say it, and put
    what the undo did on the restore's own error, which goes on to the
    caller (the undo never raises over it)."""
    outcome = _undo(claim, record)
    if error is not None:
        detail = f"the failed document restore's undo: {outcome}"
        if not outcome.clean:
            detail += f". See {claim.journal.path.name} and recover by hand"
        error.add_note(detail)
        # Operator reports often display only str(exc). Preserve the original
        # exception type, traceback and OS error number for programmatic callers.
        if isinstance(error, OSError) and error.strerror is not None:
            error.strerror = f"{error.strerror}. {detail}"
        elif isinstance(error, Exception):
            error.args = (f"{error}. {detail}",)
    if outcome.clean:
        claim.journal.remove()
        logger.warning("[documents.backup_pg] the restore failed; everything it made was taken out of its "
                       "target database and storage root (%s)", outcome)
    else:
        try:
            claim.journal.write(record)  # what this process knew of it, for the next restore's undo
        except OSError:
            logger.warning("[documents.backup_pg] a failed restore's journal could not be brought up to date",
                           exc_info=True)
        logger.error("[documents.backup_pg] the restore failed, and what it made was not all taken out of its "
                     "target (%s); %s records it -- the next restore of this storage root undoes it, or "
                     "recover by hand", outcome, claim.journal.path.name)


class _UndoOutcome:
    """What an undo did, each target on its own (recheck 9, R9-3: a failed
    undo of the database was followed by "both targets are empty again",
    which only the files' undo had found): ``database`` and ``files`` are
    ``clean`` or say what is left; :attr:`clean` only when both are."""

    def __init__(self) -> None:
        self.database = "clean"
        self.files = "clean"

    @property
    def clean(self) -> bool:
        return self.database == "clean" and self.files == "clean"

    def __str__(self) -> str:
        return f"database: {self.database}; files: {self.files}"


def _undo(claim: _Claim, record: dict[str, Any]) -> _UndoOutcome:
    """Take out what the run of *record* made, and nothing else: the tables
    it created (by name and identity, in the database that made them) and
    the files it wrote (its own folder, by its mark; what it published, by
    the files it listed; the root, when it made it and it is empty). What
    it cannot prove it made is kept and said. Never raises: the restore's
    own error is the one raised."""
    from kazma_core.db.pg_helpers import store_errors

    outcome = _UndoOutcome()
    try:
        outcome.database = _undo_database(claim, record)
    except store_errors() as exc:  # said, never raised over the restore's own error
        logger.error("[documents.backup_pg] a failed restore's document tables could not be taken out of the "
                     "target database", exc_info=True)
        names = ", ".join(sorted(record.get("dumped") or DOCUMENT_PG_TABLES))
        outcome.database = (f"not undone ({type(exc).__name__}): check {names} by hand and drop only "
                            "tables proven to belong to this failed restore")
    try:
        outcome.files = _undo_files(claim, record)
    except store_errors() as exc:  # said, never raised over the restore's own error
        logger.error("[documents.backup_pg] a failed restore's files could not be taken out of the target "
                     "storage root", exc_info=True)
        outcome.files = f"not undone ({type(exc).__name__}): empty the storage root of what this restore wrote"
    return outcome


def _undo_database(claim: _Claim, record: dict[str, Any]) -> str:
    made = {str(name): int(oid) for name, oid in (record.get("tables") or {}).items()}
    if record.get("database") != claim.identity:
        if made or record.get("phase") not in ("staging", None):
            return f"kept: its tables are in another database ({record.get('database')}); drop them there"
        return "clean"
    if made or record.get("phase") in ("restoring", "restored", "publishing"):
        dumped = set(record.get("dumped") or ())
        # A commit can precede the journal update. Conversely an older
        # journal could contain a later restore's entire OID map. A fresh
        # connection can list tables to keep, never establish ownership.
        if (record.get("phase") not in ("restored", "publishing")
                or record.get("tables_locked") is not True or not made or made.keys() != dumped):
            present = _document_tables(claim.dsn)
            if present:
                return (f"kept {', '.join(sorted(present))}: their identities were never recorded under "
                        "the original lock; check ownership and drop only this restore's tables by hand")
            return "clean"
    kept = _drop_own_tables(claim, made) if made else []
    if kept:
        return f"kept {', '.join(kept)}: not the tables this restore made"
    return "clean"


def _written_here(path: Path, entry: Any) -> bool:
    """Whether the file at *path* is the one the run wrote: the identity it
    recorded (``[digest, device, file id, size]``) and the bytes of its
    digest. Anything else -- a replacement, a change in place, another
    writer's file at that name -- is not the run's."""
    if not isinstance(entry, list) or len(entry) != 4:
        return False
    digest, *identity = entry
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode) or _identity(path) != identity:
            return False
    except FileNotFoundError:
        return False
    return _sha256_file(path) == digest


def _folders_in(top: Path) -> list[Path]:
    """*top* and every folder under it, links not followed; raises when one
    cannot be listed (an undo never takes a failed listing for empty)."""
    if not _there(top) or not stat.S_ISDIR(os.lstat(top).st_mode):
        return []

    def unread(error: OSError) -> None:
        raise error

    return [Path(folder) for folder, _dirs, _files in os.walk(top, onerror=unread)]


def _undo_files(claim: _Claim, record: dict[str, Any]) -> str:
    """Take out the files the run of *record* wrote, by their recorded
    identity (recheck 10, R10-1): in its own folder (the whole folder only
    when its mark is the run's) and at their published names, wherever an
    interrupted move left them; what is not provably the run's stays, said."""
    root = claim.root
    kept: list[str] = []
    files = record.get("files") if isinstance(record.get("files"), dict) else {}
    folders: set[Path] = set()
    staging = checked_child(root, record["staging"]) if record.get("staging") else root
    moved = set(record.get("published") or ())
    moving = record.get("moving")
    if moving:
        # An interrupted rename left its source or its destination. If both
        # exist, even identical file IDs can be another writer's hard link.
        # Withdraw the intent durably before removing the source, so another
        # interruption cannot turn that removal into evidence of a move.
        if _there(checked_child(staging, moving)):
            record["moving"] = None
            claim.journal.write(record)
        else:
            moved.add(moving)
    if record.get("staging") and _there(staging):
        try:
            mark = (staging / _STAGING_MARK).read_text(encoding="utf-8")
        except FileNotFoundError:
            mark = ""
        if mark == record["run"]:
            # The run's mark last: a removal cut short keeps the proof whose
            # the folder is, for the next restore's undo.
            _remove_proofs_last(staging, (_STAGING_MARK,))
        else:
            # Not marked as the run's: only the files it recorded go, and
            # what writing its own mark left (atomic_files' temporary name).
            for rel, entry in files.items():
                if _written_here(checked_child(staging, rel), entry):
                    checked_child(staging, rel).unlink()
                    folders.update(p for p in (staging / rel).parents if staging in p.parents)
            for left in staging.glob(f".{_STAGING_MARK}.*.tmp"):
                left.unlink()
            folders.update(_folders_in(staging))  # only the empty ones go
        if mark == record["run"] and _there(staging):
            kept.append(f"{staging.name} (could not be removed)")
    for rel, entry in sorted(files.items()):
        path = checked_child(root, rel)
        if not _there(path):
            continue
        if Path(rel).parts[0] not in moved:
            kept.append(f"{rel} (move unproven; check this destination by hand)")
        elif _written_here(path, entry):
            checked_child(root, rel).unlink()
            folders.update(p for p in path.parents if p != root and root in p.parents)
        else:
            kept.append(f"{rel} (changed, or another writer's)")
    # The folders the run moved in, and the empty ones in them its files did
    # not name (made by the store it checked them with): only empty ones go.
    for name in moved:
        folders.update(_folders_in(checked_child(root, str(name))))
    # The first cleanup may remove empty siblings. Keep the remaining
    # inventory stable across retries even when the set changes size.
    for folder in sorted(folders, key=lambda p: (-len(p.parts), p.as_posix())):
        try:
            folder.rmdir()  # only when empty: what someone else put there stays
        except FileNotFoundError:
            pass
        except OSError:
            if folder != root:
                kept.append(f"{folder.relative_to(root).as_posix()} (holds what this restore did not write)")
    if record.get("root_made") and _there(root):
        try:
            root.rmdir()
        except OSError:
            kept.append(f"{root.name} (made by this restore, holds what it did not write)")
    return "clean" if not kept else "kept " + ", ".join(kept)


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
