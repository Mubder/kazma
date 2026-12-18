"""Retention policy and crash-safe garbage collection for the document store.

Phase 9 retention. The **database is the authority**: a physical blob file or
manifest is deleted only when no live database reference requires it and the
file is older than the safety grace period. The collector is a *mark/sweep*:

* **Mark** — a read snapshot of the live reference sets (source shas, artifact
  shas, version ids, referenced blob-row ids) computed from the metadata DB.
  This is the authoritative "mark"; it is re-derivable, so a crash mid-sweep
  is harmless — re-running recomputes and continues.
* **Sweep** — walk the content-addressed tree kind-by-kind and delete only
  files whose content is not in the live set and whose mtime is older than the
  grace period. Deletions are bounded per run (``gc_max_deletions_per_run``)
  and each is an atomic ``unlink`` of a single regular file.

**Per space** (Spaces S1-12). Each space's files are in its own folder
(``storage.space_folder``: the root for the owner's space, ``spaces/<id>``
for the others), so the sweep goes folder by folder and a folder keeps only
the references of the tenants whose files it holds. A tenant of another space
whose files an older install kept in the root, and that are not copied into
its folder yet (``documents.space_files``), still counts for the root. A
folder no tenant references (an erased space) keeps nothing past the grace.

Safety invariants:

* Never deletes a referenced blob, a current version's content, or an artifact
  still referenced by a live document (content-addressed dedup preserved — a
  sha shared by any retained version/artifact is kept).
* Never recursively deletes directories; only unlinks individual regular files.
* Refuses to follow or delete through a symlink/junction, and refuses any file
  whose real path escapes the store root (traversal/junction hardening).
* ``dry_run`` reports exactly what *would* be deleted without touching disk.

Retention windows (live-read from the ConfigStore via :class:`DocumentConfig`):
expired tombstones, post-promotion quarantine copies, terminally-failed
(rejected/dead-letter) versions, unreferenced/orphan blobs + manifests, and
audit rows.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kazma_core.db.pg_helpers import store_errors
from kazma_core.spaces.row_work import install_statements

from . import live_scratch
from .config import DocumentConfig, get_document_config
from .policy import DocumentPolicy, policy_operation
from .storage import parse_staged_manifest_name

logger = logging.getLogger(__name__)

__all__ = [
    "DocumentGarbageCollector",
    "GcReport",
    "start_document_maintenance_loop",
]

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_KINDS = ("quarantine", "originals", "artifacts")


def _in_folder(folder: str, rel: str) -> str:
    """A path under a space's folder, relative to the storage root."""
    return f"{folder}/{rel}" if folder else rel


def _version_owners(marks: dict[str, Any]) -> dict[tuple[str, str], tuple[str, ...]]:
    """``(document, version) -> tenants`` of the live versions, from the
    mark's per-tenant sets (empty when the mark does not say whose)."""
    owners: dict[tuple[str, str], set[str]] = {}
    for tenant, versions in (marks.get("keep_versions_by_tenant") or {}).items():
        for pair in versions:
            owners.setdefault((str(pair[0]), str(pair[1])), set()).add(str(tenant))
    return {pair: tuple(sorted(tenants)) for pair, tenants in owners.items()}


@dataclass(frozen=True, slots=True)
class _Folder:
    """One folder of the store: a space's (the root for the owner's), and
    the live references it keeps."""

    rel: str
    root: Path
    keep_source: set[str]
    keep_artifacts: set[str]
    keep_versions: set[tuple[str, str]]
    #: The tenants whose live rows can name its files; None: any tenant's.
    tenants: tuple[str, ...] | None


@dataclass(slots=True)
class GcReport:
    """Truthful outcome of a garbage-collection run (partial failures included)."""

    dry_run: bool = False
    started_at: str = ""
    finished_at: str = ""
    deleted_blobs: int = 0
    deleted_manifests: int = 0
    deleted_blob_rows: int = 0
    deleted_staging: int = 0
    pruned_audit: int = 0
    reclaimed_bytes: int = 0
    budget: int = 0
    budget_exhausted: bool = False
    refused_symlinks: int = 0
    errors: list[str] = field(default_factory=list)
    by_kind: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "deleted_blobs": self.deleted_blobs,
            "deleted_manifests": self.deleted_manifests,
            "deleted_blob_rows": self.deleted_blob_rows,
            "deleted_staging": self.deleted_staging,
            "pruned_audit": self.pruned_audit,
            "reclaimed_bytes": self.reclaimed_bytes,
            "budget": self.budget,
            "budget_exhausted": self.budget_exhausted,
            "refused_symlinks": self.refused_symlinks,
            "errors": self.errors,
            "by_kind": self.by_kind,
        }


class DocumentGarbageCollector:
    """Reference-driven, symlink-safe collector over the content store."""

    def __init__(
        self,
        *,
        repository: Any,
        storage: Any,
        audit: Any = None,
        config: DocumentConfig | None = None,
        policy: DocumentPolicy | None = None,
        jobs: Any = None,
    ) -> None:
        self._repo = repository
        self._storage = storage
        self._audit = audit
        self._policy = policy or DocumentPolicy(config)
        self._root = Path(storage.root).resolve()
        #: The job queue (``jobs.get``), which says whether a staged parse can
        #: still be shown (:meth:`_staged_kept`); None: every unpublished
        #: staged parse is kept (the safe side).
        self._jobs = jobs

    # ── Public entry ─────────────────────────────────────────────────────

    @policy_operation
    @install_statements("the garbage collection, over every space's catalog")
    def collect(self, *, dry_run: bool = False) -> GcReport:
        """Run one bounded mark/sweep pass and return a truthful report."""
        cfg = self._policy.current
        now = datetime.now(UTC)
        report = GcReport(
            dry_run=dry_run,
            started_at=now.isoformat(),
            budget=int(cfg.gc_max_deletions_per_run),
        )
        try:
            marks = self._mark(cfg, now)
        except Exception as exc:  # noqa: BLE001 - report, don't fabricate success
            report.errors.append(f"mark_failed:{type(exc).__name__}")
            report.finished_at = datetime.now(UTC).isoformat()
            logger.warning("[documents.retention] mark phase failed", exc_info=True)
            return report

        budget = int(cfg.gc_max_deletions_per_run)
        grace = timedelta(seconds=int(cfg.gc_grace_seconds))
        quarantine_window = timedelta(days=int(cfg.retention_quarantine_days))

        folders = self._folders(marks, report)
        # Sweep physical blob files folder by folder, kind by kind.
        for folder in folders:
            for kind in _KINDS:
                if budget <= 0:
                    report.budget_exhausted = True
                    break
                budget = self._sweep_kind(
                    kind,
                    folder=folder,
                    now=now,
                    grace=grace,
                    quarantine_window=quarantine_window,
                    budget=budget,
                    report=report,
                    dry_run=dry_run,
                )

        # Scratch a crash left behind: upload spools, staged copies, parser
        # and operation run directories (2026-10-13, F08 -- none was swept).
        if budget > 0:
            budget = self._sweep_scratch(now=now, grace=grace, budget=budget, report=report, dry_run=dry_run)

        # Sweep manifests.
        owners = _version_owners(marks)
        for folder in folders:
            if budget <= 0:
                report.budget_exhausted = True
                break
            budget = self._sweep_manifests(
                folder=folder, now=now, grace=grace, budget=budget, report=report, dry_run=dry_run,
                owners=owners,
            )

        # Prune orphan blob rows (metadata only; physical files handled above).
        if budget > 0 and not dry_run:
            try:
                budget = self._prune_blob_rows(marks=marks, now=now, grace=grace, budget=budget, report=report)
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"blob_rows:{type(exc).__name__}")
        elif budget > 0 and dry_run:
            report.deleted_blob_rows = self._count_orphan_blob_rows(marks=marks, now=now, grace=grace)
        if budget > 0 and not dry_run:
            try:
                budget = self._sweep_idle_catalog(cfg, now=now, grace=grace, budget=budget, report=report)
            except Exception as exc:  # noqa: BLE001 - report, don't fabricate success
                report.errors.append(f"idle_catalog:{type(exc).__name__}")
                logger.warning("[documents.retention] the idle catalog could not be swept", exc_info=True)

        # Prune audit rows past retention.
        if self._audit is not None and int(cfg.retention_audit_days) > 0:
            cutoff = (now - timedelta(days=int(cfg.retention_audit_days))).isoformat()
            try:
                if dry_run:
                    report.pruned_audit = 0
                else:
                    report.pruned_audit = self._audit.prune_older_than(
                        cutoff_iso=cutoff, max_rows=int(cfg.gc_max_deletions_per_run)
                    )
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"audit_prune:{type(exc).__name__}")

        report.finished_at = datetime.now(UTC).isoformat()
        return report

    # ── Mark phase ───────────────────────────────────────────────────────

    def _mark(self, cfg: DocumentConfig, now: datetime) -> dict[str, Any]:
        """Compute the authoritative live reference sets from the DB."""
        tombstone_cutoff = (now - timedelta(days=int(cfg.retention_tombstone_days))).isoformat()
        rejected_cutoff = (now - timedelta(days=int(cfg.retention_rejected_days))).isoformat()
        dead_cutoff = (now - timedelta(days=int(cfg.retention_dead_letter_days))).isoformat()
        if hasattr(self._repo, "gc_mark"):
            return self._repo.gc_mark(
                tombstone_cutoff=tombstone_cutoff,
                rejected_cutoff=rejected_cutoff,
                dead_cutoff=dead_cutoff,
            )

        conn = self._repo._conn  # noqa: SLF001 - shared read connection
        lock = self._repo._lock  # noqa: SLF001
        with lock:
            has_jobs = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_jobs'"
                ).fetchone()
                is not None
            )
            if has_jobs:
                keep_source = {
                    row["source_sha256"]
                    for row in conn.execute(
                        """
                        SELECT DISTINCT v.source_sha256 AS source_sha256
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
                }
            else:
                # No durable-job table (metadata-only store) — keep every
                # source referenced by a non-expired-tombstone version.
                keep_source = {
                    row["source_sha256"]
                    for row in conn.execute(
                        """
                        SELECT DISTINCT v.source_sha256 AS source_sha256
                        FROM document_versions v
                        JOIN documents d
                          ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                        WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                        """,
                        (tombstone_cutoff,),
                    ).fetchall()
                }
            keep_artifacts = {
                row["sha256"]
                for row in conn.execute(
                    """
                    SELECT DISTINCT b.sha256 AS sha256
                    FROM document_artifacts a
                    JOIN document_blobs b
                      ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                    JOIN documents d
                      ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                    """,
                    (tombstone_cutoff,),
                ).fetchall()
            }
            keep_versions = {
                (row["document_id"], row["id"])
                for row in conn.execute(
                    """
                    SELECT v.id AS id, v.document_id AS document_id
                    FROM document_versions v
                    JOIN documents d
                      ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                    WHERE (d.deleted_at IS NULL OR d.deleted_at >= ?)
                    """,
                    (tombstone_cutoff,),
                ).fetchall()
            }
            referenced_blob_ids = {
                row["blob_id"]
                for row in conn.execute(
                    """
                    SELECT source_blob_id AS blob_id FROM document_versions
                    UNION
                    SELECT blob_id AS blob_id FROM document_artifacts
                    """
                ).fetchall()
            }
        return {
            "keep_source": keep_source,
            "keep_artifacts": keep_artifacts,
            "keep_versions": keep_versions,
            "referenced_blob_ids": referenced_blob_ids,
        }

    # ── Sweep helpers ────────────────────────────────────────────────────

    #: Scratch areas under the storage root: (folder, entries are directories).
    _SCRATCH = ((".upload-staging", False), (".stage", True), ("parser-runs", True), ("operation-runs", True))

    def _sweep_scratch(
        self, *, now: datetime, grace: timedelta, budget: int, report: GcReport, dry_run: bool
    ) -> int:
        cutoff = (now - grace).timestamp()
        for folder, directories in self._SCRATCH:
            base = self._root / folder
            if not base.is_dir() or base.is_symlink():
                continue
            for entry in sorted(base.iterdir()):
                if budget <= 0:
                    report.budget_exhausted = True
                    return budget
                if entry.is_symlink():
                    report.refused_symlinks += 1
                    continue
                if live_scratch.is_held(entry):
                    # A running operation's stage, however old its mtime
                    # (audit 2026-10-26 AUD-023: a long OCR run lost its
                    # source to this sweep and restarted from page 1).
                    continue
                try:
                    newest = entry.stat().st_mtime
                    if entry.is_dir():
                        for child in entry.iterdir():
                            newest = max(newest, child.lstat().st_mtime)
                except OSError:
                    continue
                if newest >= cutoff or entry.is_dir() != directories:
                    continue
                if dry_run:
                    report.deleted_staging += 1
                    budget -= 1
                    continue
                try:
                    if entry.is_dir():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
                except OSError as exc:
                    report.errors.append(f"scratch:{folder}:{type(exc).__name__}")
                    continue
                report.deleted_staging += 1
                budget -= 1
        return budget

    def _sweep_kind(
        self,
        kind: str,
        *,
        folder: _Folder,
        now: datetime,
        grace: timedelta,
        quarantine_window: timedelta,
        budget: int,
        report: GcReport,
        dry_run: bool,
    ) -> int:
        base = folder.root / kind / "sha256"
        if not base.exists():
            return budget
        grace_cutoff = now - grace
        quarantine_cutoff = now - quarantine_window
        keep_source = folder.keep_source
        keep_artifacts = folder.keep_artifacts

        for path, sha, mtime, is_staging in self._iter_files(base, report):
            if budget <= 0:
                report.budget_exhausted = True
                break
            if is_staging:
                # Interrupted .incoming-* staging temp — remove if stale.
                if mtime < grace_cutoff:
                    if self._delete_file(path, report, dry_run):
                        report.deleted_staging += 1
                        budget -= 1
                continue
            if sha is None:
                continue

            deletable = False
            if kind == "artifacts":
                deletable = sha not in keep_artifacts and mtime < grace_cutoff
            elif kind == "originals":
                deletable = sha not in keep_source and mtime < grace_cutoff
            elif kind == "quarantine":
                if sha not in keep_source and mtime < grace_cutoff:
                    deletable = True
                elif self._originals_exists(folder, sha) and mtime < quarantine_cutoff:
                    # Redundant untrusted copy after successful promotion.
                    deletable = True

            if not deletable:
                continue
            if not dry_run and self._is_live_reference(folder, kind=kind, sha=sha):
                # Close the mark/sweep TOCTOU window: ingestion may have
                # published a reference after the mark snapshot.
                continue
            size = 0
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if self._delete_file(path, report, dry_run):
                report.deleted_blobs += 1
                report.reclaimed_bytes += size
                report.by_kind[kind] = report.by_kind.get(kind, 0) + 1
                budget -= 1
        return budget

    def _pinned(self, rel: str) -> bool:
        """A running backup's snapshot still needs this file (F06)."""
        from .backup_pg import backup_pins

        return rel in backup_pins(self._root)

    def _is_live_reference(self, folder: _Folder, *, kind: str, sha: str) -> bool:
        """Recheck authoritative references immediately before unlink: a live
        row of one of the folder's tenants (any tenant's when the mark could
        not say whose)."""
        if self._pinned(_in_folder(folder.rel, f"{kind}/sha256/{sha[:2]}/{sha[2:4]}/{sha}")):
            return True
        if hasattr(self._repo, "gc_is_live_reference"):
            if folder.tenants is None:
                return bool(self._repo.gc_is_live_reference(kind=kind, sha=sha))
            return bool(self._repo.gc_is_live_reference(kind=kind, sha=sha, tenant_ids=folder.tenants))

        conn = self._repo._conn  # noqa: SLF001
        lock = self._repo._lock  # noqa: SLF001
        with lock:
            if kind == "artifacts":
                row = conn.execute(
                    """
                    SELECT 1
                    FROM document_artifacts a
                    JOIN document_blobs b
                      ON b.id = a.blob_id AND b.tenant_id = a.tenant_id
                    JOIN documents d
                      ON d.id = a.document_id AND d.tenant_id = a.tenant_id
                    WHERE b.sha256 = ? AND b.storage_kind = 'artifacts'
                      AND d.deleted_at IS NULL
                    LIMIT 1
                    """,
                    (sha,),
                ).fetchone()
                return row is not None
            if kind == "originals":
                row = conn.execute(
                    """
                    SELECT 1
                    FROM document_versions v
                    JOIN document_blobs b
                      ON b.id = v.source_blob_id AND b.tenant_id = v.tenant_id
                    JOIN documents d
                      ON d.id = v.document_id AND d.tenant_id = v.tenant_id
                    WHERE b.sha256 = ? AND d.deleted_at IS NULL
                    LIMIT 1
                    """,
                    (sha,),
                ).fetchone()
                return row is not None
        return False

    def _sweep_manifests(
        self,
        *,
        folder: _Folder,
        now: datetime,
        grace: timedelta,
        budget: int,
        report: GcReport,
        dry_run: bool,
        owners: dict[tuple[str, str], tuple[str, ...]] | None = None,
    ) -> int:
        base = folder.root / "manifests"
        if not base.exists():
            return budget
        grace_cutoff = now - grace
        keep_versions = folder.keep_versions
        try:
            doc_dirs = [d for d in os.scandir(base) if d.is_dir(follow_symlinks=False)]
        except OSError:
            return budget
        for doc_entry in doc_dirs:
            if budget <= 0:
                report.budget_exhausted = True
                break
            doc_id = doc_entry.name
            try:
                files = list(os.scandir(doc_entry.path))
            except OSError:
                continue
            for entry in files:
                if budget <= 0:
                    report.budget_exhausted = True
                    break
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    if entry.is_symlink():
                        report.refused_symlinks += 1
                    continue
                if not entry.name.endswith(".json"):
                    continue
                version_id = entry.name[:-5]
                if (doc_id, version_id) in keep_versions:
                    continue
                path = Path(entry.path)
                try:
                    mtime = datetime.fromtimestamp(entry.stat().st_mtime, tz=UTC)
                except OSError:
                    continue
                if mtime >= grace_cutoff:
                    continue
                staged = parse_staged_manifest_name(entry.name)
                if staged is not None and (doc_id, staged[0]) in keep_versions and self._staged_kept(
                        folder, doc_id, staged, owners or {}, report,
                        manifest=base / doc_id / f"{staged[0]}.json"):
                    continue
                if not dry_run and self._pinned(_in_folder(folder.rel, f"manifests/{doc_id}/{entry.name}")):
                    continue
                if self._delete_file(path, report, dry_run):
                    report.deleted_manifests += 1
                    budget -= 1
        return budget

    def _staged_kept(
        self,
        folder: _Folder,
        doc_id: str,
        staged: tuple[str, str, int],
        owners: dict[tuple[str, str], tuple[str, ...]],
        report: GcReport,
        *,
        manifest: Path,
    ) -> bool:
        """Whether a live version's staged parse (``(version, job, attempt)``)
        past its grace is kept. One rule (recheck 5):

        * While the version's authoritative job -- its newest ready job --
          has no whole record (an older build made it ready, or the record is
          partial or malformed), EVERY staged parse of the version is kept:
          the upgrade records one only with positive evidence, and a version
          it cannot settle needs reprocessing with all its files kept.
        * Otherwise a parse is kept only while it can still be shown: its job
          has not ended (it may still be verified), or it is the attempt the
          authoritative job recorded and the version's manifest (*manifest*)
          does not hold the recorded bytes yet. An older ready job's parse,
          an older draft of the recorded job, and a parse of a job that ended
          without becoming ready (cancelled, failed, rejected) or does not
          exist can never be shown (recheck 2, X9; recheck 3).

        The VERSION is asked first (recheck 6, Z2): while it is not settled,
        every staged parse in its folder is kept -- one of a job that is not
        there, or not the version's, too -- before any job is looked up.

        With no queue to ask, or one that cannot answer, an unpublished parse
        is kept (the safe side). The file's names are judged on their own,
        before the queue is asked: a lookup that fails for any reason -- a
        store error, or a row the store holds that does not decode (a job id
        stored as binary) -- keeps the file and is said in the report, never
        taken as "not a version" or "no such job" (recheck 7, Z2)."""
        from .jobs import RECORDED, TERMINAL_STATES
        from .models import DocumentId, DocumentJobState, JobId, VersionId

        published = manifest.is_file()
        version_id, job_id, attempt = staged
        if self._jobs is None:
            return not published
        tenants = owners.get((doc_id, version_id)) or folder.tenants
        if not tenants:
            return not published  # whose version it is is unknown
        try:
            DocumentId(doc_id)
            VersionId(version_id)
            named_version = True
        except ValueError:
            named_version = False  # not a version's name: its job decides, below
        try:
            identifier: JobId | None = JobId(job_id)
        except ValueError:
            identifier = None  # not a job's name: never shown
        try:
            for tenant in tenants if named_version else ():
                current = self._jobs.ready_parse(tenant_id=tenant, document_id=doc_id, version_id=version_id)
                if current is not None and current.state != RECORDED:
                    return True  # the version is not settled: all its files are kept
            job = None
            for tenant in tenants if identifier is not None else ():
                job = self._jobs.get(tenant_id=tenant, job_id=identifier)
                if job is not None:
                    break
        except (*store_errors(), LookupError, AttributeError) as exc:  # kept, and said in the report
            self._staged_error(report, exc)
            return True
        if job is None:
            return False
        if job.state not in TERMINAL_STATES:
            return True  # still running: it may yet be verified
        try:
            current = self._jobs.ready_parse(tenant_id=job.tenant_id, document_id=job.document_id,
                                             version_id=job.version_id)
        except (*store_errors(), LookupError, AttributeError) as exc:  # kept, and said in the report
            self._staged_error(report, exc)
            return True
        if current is not None and current.state != RECORDED:
            return True  # the version is not settled: all its files are kept
        if job.state is not DocumentJobState.READY or current is None or str(current.job_id) != str(job.id):
            return False
        record = current.publication
        if record is None or record.attempt is None or int(attempt) != int(record.attempt):
            return False
        try:
            return not record.holds(manifest.read_bytes())
        except OSError:
            return True  # not published yet: the first read needs it

    @staticmethod
    def _staged_error(report: GcReport, exc: BaseException) -> None:
        if not any(error.startswith("staged_jobs:") for error in report.errors):
            report.errors.append(f"staged_jobs:{type(exc).__name__}")

    def _iter_files(self, base: Path, report: GcReport):
        """Yield (path, sha_or_None, mtime, is_staging) for regular files only.

        Walks the ``{kind}/sha256`` tree without following symlinks. A symlink
        or a file whose real path escapes the store root is refused (never
        followed, never deleted).
        """
        root_real = os.path.realpath(self._root)
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            # Do not descend into symlinked directories (junction hardening).
            pruned = []
            for d in list(dirnames):
                full = os.path.join(dirpath, d)
                if os.path.islink(full):
                    report.refused_symlinks += 1
                    pruned.append(d)
            for d in pruned:
                dirnames.remove(d)
            for name in filenames:
                full = os.path.join(dirpath, name)
                try:
                    if os.path.islink(full):
                        report.refused_symlinks += 1
                        continue
                    real = os.path.realpath(full)
                    if not (real == root_real or real.startswith(root_real + os.sep)):
                        report.refused_symlinks += 1
                        continue
                    st = os.stat(full, follow_symlinks=False)
                    mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC)
                except OSError:
                    continue
                is_staging = name.startswith(".incoming-") or name.startswith(".")
                sha = name if _SHA_RE.fullmatch(name) else None
                if sha is None and not is_staging:
                    # Unexpected file that isn't a sha blob or a staging temp.
                    continue
                yield Path(full), sha, mtime, is_staging

    def _originals_exists(self, folder: _Folder, sha: str) -> bool:
        """The promoted original of *sha* is in the same folder and whole."""
        path = folder.root / "originals" / "sha256" / sha[:2] / sha[2:4] / sha
        try:
            if not path.is_file() or path.is_symlink():
                return False
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
            return digest.hexdigest() == sha
        except OSError:
            return False

    # ── Folders: one per space ───────────────────────────────────────────

    def _space_dirs(self, report: GcReport) -> list[str]:
        """The folders under ``spaces/``, as ``spaces/<name>``: real
        directories only, never one a link or junction leads out of."""
        from .storage import SPACES_DIR

        base = self._root / SPACES_DIR
        if not base.is_dir() or base.is_symlink():
            return []
        base_real = os.path.realpath(base)
        found: list[str] = []
        try:
            entries = sorted(os.scandir(base), key=lambda entry: entry.name)
        except OSError as exc:
            # No space's folder is swept this run; said, never "none there".
            report.errors.append(f"space_folders:{type(exc).__name__}")
            logger.warning("[documents.retention] the spaces' folders could not be listed (%s); "
                           "none of them is swept this run", type(exc).__name__)
            return []
        for entry in entries:
            if entry.is_symlink() or os.path.realpath(entry.path) != os.path.join(base_real, entry.name):
                report.refused_symlinks += 1
                continue
            if entry.is_dir(follow_symlinks=False):
                found.append(f"{SPACES_DIR}/{entry.name}")
        return found

    def _folders(self, marks: dict[str, Any], report: GcReport) -> list[_Folder]:
        """Each folder of the store with the references it keeps.

        **The root keeps every tenant's references** (its live recheck asks
        any tenant): before Spaces is enforced every tenant writes there, and
        once it is the root keeps its copy of a space's files in this release
        (``documents.space_files``), so an older build -- a revert -- reads
        every document there. ``spaces/<f>`` keeps only its own tenants'. A
        mark that does not say whose (an older repository) makes every folder
        keep every reference.
        """
        from kazma_core.spaces.scope import valid_space_id

        from .storage import space_folder

        existing = self._space_dirs(report)
        everything = _Folder(rel="", root=self._root, keep_source=set(marks["keep_source"]),
                             keep_artifacts=set(marks["keep_artifacts"]),
                             keep_versions=set(marks["keep_versions"]), tenants=None)
        by_source = marks.get("keep_source_by_tenant")
        by_artifact = marks.get("keep_artifacts_by_tenant")
        by_version = marks.get("keep_versions_by_tenant")
        if by_source is None or by_artifact is None or by_version is None:
            return [everything, *(
                _Folder(rel=rel, root=self._root / rel, keep_source=everything.keep_source,
                        keep_artifacts=everything.keep_artifacts,
                        keep_versions=everything.keep_versions, tenants=None)
                for rel in existing
            )]
        groups: dict[str, set[str]] = {}
        for tenant in set(by_source) | set(by_artifact) | set(by_version):
            try:
                folder = space_folder(tenant)
            except ValueError:
                continue  # no name, no folder: its files are the root's, kept above
            if folder:
                groups.setdefault(folder, set()).add(tenant)
        for rel in existing:
            members = groups.setdefault(rel, set())
            name = rel.split("/", 1)[1]
            if valid_space_id(name):
                # A space that published after the mark is still asked about.
                members.add(name)
        return [everything, *(
            _Folder(
                rel=rel,
                root=self._root / rel,
                keep_source=set().union(*(by_source.get(t, set()) for t in members)),
                keep_artifacts=set().union(*(by_artifact.get(t, set()) for t in members)),
                keep_versions=set().union(*(by_version.get(t, set()) for t in members)),
                tenants=tuple(sorted(members)),
            )
            for rel, members in sorted(groups.items())
        )]

    def _delete_file(self, path: Path, report: GcReport, dry_run: bool) -> bool:
        if dry_run:
            return True
        try:
            if path.is_symlink():
                report.refused_symlinks += 1
                return False
            path.unlink()
            return True
        except OSError as exc:
            report.errors.append(f"unlink:{type(exc).__name__}")
            logger.debug("[documents.retention] unlink failed for a blob", exc_info=True)
            return False

    def _sweep_idle_catalog(
        self, cfg: DocumentConfig, *, now: datetime, grace: timedelta, budget: int, report: GcReport
    ) -> int:
        """Orphan blob rows of the Postgres catalog when the install keeps its
        catalog in SQLite (2026-11, FA-205).

        Live, the document catalog is SQLite and the jobs are on Postgres,
        whose ``document_blobs`` kept a row from a time the catalog was there
        (2026-08-14): no document, no version, and no GC pass ever read that
        table. The same mark and the same rule as the catalog in use (an
        unreferenced row past the grace) run against it; nothing else there
        is touched.
        """
        if getattr(self._repo, "backend_name", "") == "postgres":
            return budget  # the catalog in use IS Postgres: swept above
        from kazma_core.db.pg_helpers import get_pool, use_postgres

        if not use_postgres():
            return budget
        pool = get_pool()
        row = pool.execute_one("SELECT to_regclass('document_blobs') IS NOT NULL AS present")
        if not row or not row["present"]:
            return budget
        from .repository_pg import PostgresDocumentRepository

        idle = DocumentGarbageCollector(
            repository=PostgresDocumentRepository(pool, tenant_quota_bytes=int(cfg.quota_tenant_bytes)),
            storage=self._storage,
            policy=self._policy,
        )
        before = report.deleted_blob_rows
        budget = idle._prune_blob_rows(marks=idle._mark(cfg, now), now=now, grace=grace,
                                       budget=budget, report=report)
        if report.deleted_blob_rows > before:
            logger.info("[documents.retention] removed %d orphan blob row(s) from the idle Postgres catalog",
                        report.deleted_blob_rows - before)
        return budget

    def _count_orphan_blob_rows(
        self, *, marks: dict[str, Any], now: datetime, grace: timedelta
    ) -> int:
        cutoff = (now - grace).isoformat()
        referenced = marks["referenced_blob_ids"]
        if hasattr(self._repo, "gc_old_unreferenced_blob_ids"):
            return len(
                self._repo.gc_old_unreferenced_blob_ids(
                    cutoff_iso=cutoff, referenced=referenced, limit=10_000
                )
            )
        conn = self._repo._conn  # noqa: SLF001
        lock = self._repo._lock  # noqa: SLF001
        with lock:
            rows = conn.execute(
                "SELECT id FROM document_blobs WHERE created_at < ?", (cutoff,)
            ).fetchall()
        return sum(1 for r in rows if r["id"] not in referenced)

    def _prune_blob_rows(
        self, *, marks: dict[str, Any], now: datetime, grace: timedelta, budget: int, report: GcReport
    ) -> int:
        cutoff = (now - grace).isoformat()
        referenced = marks["referenced_blob_ids"]
        if hasattr(self._repo, "gc_old_unreferenced_blob_ids") and hasattr(
            self._repo, "gc_delete_blob_ids"
        ):
            to_delete = self._repo.gc_old_unreferenced_blob_ids(
                cutoff_iso=cutoff, referenced=referenced, limit=budget
            )
            n = int(self._repo.gc_delete_blob_ids(to_delete))
            report.deleted_blob_rows += n
            return max(0, budget - n)
        conn = self._repo._conn  # noqa: SLF001
        lock = self._repo._lock  # noqa: SLF001
        with lock:
            rows = conn.execute(
                "SELECT id FROM document_blobs WHERE created_at < ? ORDER BY created_at ASC",
                (cutoff,),
            ).fetchall()
            to_delete = [r["id"] for r in rows if r["id"] not in referenced][:budget]
            for blob_id in to_delete:
                try:
                    conn.execute("DELETE FROM document_blobs WHERE id = ?", (blob_id,))
                    report.deleted_blob_rows += 1
                    budget -= 1
                except Exception:  # noqa: BLE001
                    report.errors.append("blob_row_delete")
        return budget


# ── Scheduled maintenance lifecycle loop (cancellable) ───────────────────

_MAINTENANCE_FIRST_DELAY_SECONDS = 180


def start_document_maintenance_loop(
    *,
    first_delay_seconds: int = _MAINTENANCE_FIRST_DELAY_SECONDS,
):
    """Start the periodic document GC loop (fire-and-forget asyncio task).

    Reads ``documents.gc.*`` live from the ConfigStore each run, so Settings
    changes apply without a restart. Respects the global shutdown flag and is
    cancellable. Never raises — a failed run is logged and the loop continues.
    Returns the created :class:`asyncio.Task`.
    """
    import asyncio

    async def _loop() -> None:
        await asyncio.sleep(max(0, first_delay_seconds))
        while True:
            try:
                from kazma_core.shutdown import is_shutting_down

                if is_shutting_down():
                    logger.info("[documents.retention] maintenance loop exiting (shutdown)")
                    return
                from kazma_core.db import availability

                # Its settings and (on Postgres) its catalog are the
                # database's: a pass during an outage only fails.
                if await availability.wait_while_away():
                    return
                from .config import get_document_rollout

                # Both are settings reads (a snapshot of documents.*): off the
                # loop (audit 2026-10-26 AUD-111).
                cfg = await asyncio.to_thread(get_document_config)
                rollout = await asyncio.to_thread(get_document_rollout)
                if rollout.enabled and cfg.gc_enabled and cfg.gc_auto_maintain:
                    run = asyncio.create_task(asyncio.to_thread(_run_once))
                    try:
                        await asyncio.shield(run)
                    except asyncio.CancelledError:
                        # A thread cannot be cancelled safely. Wait for the
                        # bounded pass before allowing repository shutdown.
                        await run
                        raise
                else:
                    logger.debug(
                        "[documents.retention] auto-maintain or durable writes disabled; skipping"
                    )
                interval_hours = max(1, int(cfg.gc_interval_hours))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - loop must survive any failure
                logger.warning("[documents.retention] maintenance iteration failed: %s", exc)
                interval_hours = 6
            await asyncio.sleep(interval_hours * 3600)

    return asyncio.create_task(_loop())


def _run_once() -> None:
    """Run a single automatic GC pass via the shared ingestion coordinator."""
    try:
        from .ingestion import get_ingestion_service

        service = get_ingestion_service()
        report = service.run_maintenance(dry_run=False)
        logger.info(
            "[documents.retention] gc: blobs=%d manifests=%d rows=%d audit=%d reclaimed=%dB",
            report.get("deleted_blobs", 0),
            report.get("deleted_manifests", 0),
            report.get("deleted_blob_rows", 0),
            report.get("pruned_audit", 0),
            report.get("reclaimed_bytes", 0),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[documents.retention] automatic gc failed: %s", exc)
