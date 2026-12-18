"""Verified content-addressed storage for document source and derived bytes.

**Kept per space** (Spaces S1-12). Once Spaces is enforced every byte of a
document -- its quarantined and promoted original, its artifacts, its parsed
manifest -- is written to its space's own folder, so one space can be
exported or erased alone. A store is asked as ``storage.for_space(tenant_id)``;
there is no call that reads or writes content without naming a space. The
folder is :func:`space_folder`:

* the owner's space (``default``) is the storage root itself, as before
  Spaces: an install's documents do not move (plan section 7, "a mapping,
  not a move");
* any other space is ``spaces/<space id>/`` under the root (a tenant that is
  not a space id, from an older install, gets ``spaces/_t<hash>/``).

**Before Spaces is enforced nothing changes** (:func:`writes_folder`): every
tenant's files are written to the root, where they always were -- the older
multi-user mode's tenants and a retired memory mode's (``telegram``) too, so
a chat finds its documents where it always did and an older build (a revert)
reads every file. Once enforced, the files an older install kept in the root
are copied into their space's folder, journaled and safe to interrupt
(``documents.space_files``).

**Reads look in both places** (:func:`blob_rels`): the space's folder, then
the root. The root keeps a copy of every tenant's file in this release
(garbage collection never removes a root file a live row of any tenant
names), so an older build, which reads the root only, still reads every
document after a revert. Removing the root copies of a space's files is a
later step, after S1-33.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Protocol

from .models import DocumentId, PublishedParse, VersionId

logger = logging.getLogger(__name__)

__all__ = [
    "BlobChecksumError",
    "BlobTooLargeError",
    "BlobLengthError",
    "ContentAddressedStorage",
    "SPACES_DIR",
    "SPACE_FILES_JOURNAL",
    "SpaceStorage",
    "StorageUncertain",
    "StoredBlob",
    "blob_digest",
    "blob_rel",
    "blob_rels",
    "bounded_stream_digest",
    "first_present",
    "manifest_identity",
    "manifest_rel",
    "manifest_rels",
    "parse_staged_manifest_name",
    "space_folder",
    "writes_folder",
    "StorageQuotaExceeded",
    "StorageQuotaExceededError",
]

#: The folder under the storage root that holds every space but the owner's.
SPACES_DIR = "spaces"

#: The record of which tenants' files are in their space's folder
#: (``documents.space_files``), at the storage root.
SPACE_FILES_JOURNAL = ".space-files.json"


def space_folder(tenant_id: str) -> str:
    """The folder of a space's content, relative to the storage root, with
    ``/`` separators: ``""`` for the owner's space, ``spaces/<id>`` for any
    other. The one answer every reader and writer of document files asks
    (storage, garbage collection, backups, the migration export)."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id

    tenant = str(tenant_id or "").strip()
    if not tenant:
        raise ValueError("a document's files need its space")
    if tenant == OWNER_SPACE_ID:
        return ""
    if valid_space_id(tenant):
        return f"{SPACES_DIR}/{tenant}"
    # A tenant an older install named freely: never a path of its own.
    return f"{SPACES_DIR}/_t{hashlib.sha256(tenant.encode('utf-8')).hexdigest()[:32]}"


def _join(folder: str, rel: str) -> str:
    return f"{folder}/{rel}" if folder else rel


def blob_rel(tenant_id: str, kind: str, sha256: str) -> str:
    """A blob's path relative to the storage root (``/`` separators)."""
    digest = _validate_sha256(sha256)
    return _join(space_folder(tenant_id), f"{_validate_kind(kind)}/sha256/{digest[:2]}/{digest[2:4]}/{digest}")


def _path_part(value: Any) -> str:
    """An id read from the catalog, as one path segment. Backups and the
    migration export take ids as the catalog holds them (they never
    validated their shape); a separator or a parent step is refused."""
    text = str(value)
    if not text or "/" in text or "\\" in text or text in {".", ".."}:
        raise ValueError(f"not an id: {text!r}")
    return text


def manifest_rel(tenant_id: str, document_id: Any, version_id: Any) -> str:
    """A version manifest's path relative to the storage root."""
    return _join(space_folder(tenant_id),
                 f"manifests/{_path_part(document_id)}/{_path_part(version_id)}.json")


def legacy_blob_rel(kind: str, sha256: str) -> str:
    """Where every tenant's blob lived before Spaces: the root's own tree."""
    digest = _validate_sha256(sha256)
    return f"{_validate_kind(kind)}/sha256/{digest[:2]}/{digest[2:4]}/{digest}"


def legacy_manifest_rel(document_id: Any, version_id: Any) -> str:
    return f"manifests/{_path_part(document_id)}/{_path_part(version_id)}.json"


def writes_folder(tenant_id: str) -> str:
    """Where a space's new files are written now, relative to the storage
    root: its own folder (:func:`space_folder`) once Spaces is enforced; the
    root before, for every tenant, as before Spaces. Enforcement is a flag
    kept in memory (``spaces.scope.spaces_enforced``): no settings read."""
    from kazma_core.spaces.scope import spaces_enforced

    folder = space_folder(tenant_id)
    return folder if folder and spaces_enforced() else ""


def blob_rels(tenant_id: str, kind: str, sha256: str) -> tuple[str, ...]:
    """Every place a space's blob can be, relative to the storage root, in
    the order to read it: the space's own folder, then the root (where it was
    written before Spaces was enforced, and where its copy stays)."""
    own = blob_rel(tenant_id, kind, sha256)
    root = legacy_blob_rel(kind, sha256)
    return (own,) if own == root else (own, root)


def manifest_rels(tenant_id: str, document_id: Any, version_id: Any) -> tuple[str, ...]:
    """Every place a version's manifest can be (as :func:`blob_rels`)."""
    own = manifest_rel(tenant_id, document_id, version_id)
    root = legacy_manifest_rel(document_id, version_id)
    return (own,) if own == root else (own, root)


_BLOB_REL_RE = re.compile(
    r"^(?:spaces/[^/]+/)?(?:quarantine|originals|artifacts)/sha256/([0-9a-f]{2})/([0-9a-f]{2})/([0-9a-f]{64})$"
)


def blob_digest(rel: str) -> str | None:
    """The digest the catalog holds for the content blob at *rel* (a path
    :func:`blob_rel` or :func:`legacy_blob_rel` made: a blob is named by its
    digest), or None when *rel* names no blob (a manifest, a catalog file).
    A copy of a blob is intact only when its bytes hash to this."""
    match = _BLOB_REL_RE.match(str(rel).replace("\\", "/"))
    if match is None or not match.group(3).startswith(match.group(1) + match.group(2)):
        return None
    return match.group(3)


_MANIFEST_REL_RE = re.compile(r"^(?:spaces/[^/]+/)?manifests/([^/]+)/([^/]+)\.json$")


def manifest_identity(rel: str) -> tuple[str, str] | None:
    """``(document id, version id)`` a version manifest at *rel* must be of
    (a path :func:`manifest_rel` or :func:`legacy_manifest_rel` made), or
    None when *rel* names no manifest (a blob, a catalog file). A copy of a
    manifest is intact only when it is that version's, whole
    (``models.checked_manifest``); any other ``.json`` under ``manifests/``
    names no version and is damaged by the same rule."""
    match = _MANIFEST_REL_RE.match(str(rel).replace("\\", "/"))
    return (match.group(1), match.group(2)) if match else None


def first_present(root: Path, rels: tuple[str, ...]) -> str:
    """The first of *rels* that is a file under *root*; the first of them
    when none is (the place a missing object is reported at)."""
    for rel in rels:
        if (root / rel).is_file():
            return rel
    return rels[0]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_KINDS = frozenset({"quarantine", "originals", "artifacts"})
_COPY_CHUNK_SIZE = 1024 * 1024


class StorageUncertain(OSError):
    """A lookup that could not be completed: a folder that could not be
    listed, or listed only in part, or a file that could not be read. Neither
    presence nor absence is known -- never evidence of either (recheck 6,
    B3). Raised only by the lookups that say so (``strict``)."""


class BlobTooLargeError(ValueError):
    """Raised before an over-limit stream can be promoted."""


class BlobChecksumError(IOError):
    """Raised when supplied or persisted bytes do not match their checksum."""


class BlobLengthError(ValueError):
    """A declared stream length must match before immutable publication."""


class StorageQuotaExceededError(ValueError):
    """Raised when a new tenant reference would exceed its configured quota."""


StorageQuotaExceeded = StorageQuotaExceededError


class _QuotaRepository(Protocol):
    def tenant_referenced_blob_bytes(self, *, tenant_id: str) -> int: ...

    def tenant_references_sha256(
        self, *, tenant_id: str, sha256: str, storage_kind: str | None = None
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class StoredBlob:
    """Result of a verified content-addressed write."""

    sha256: str
    byte_size: int
    kind: str
    path: Path
    reused: bool


def _validate_kind(kind: str) -> str:
    if kind not in _KINDS:
        raise ValueError(f"invalid blob kind: {kind!r}")
    return kind


def _validate_sha256(value: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError("sha256 must contain exactly 64 lowercase hexadecimal characters")
    return value


def _chunks(source: BinaryIO | Iterable[bytes]) -> Iterator[bytes]:
    read = getattr(source, "read", None)
    if callable(read):
        while True:
            chunk = read(_COPY_CHUNK_SIZE)
            if not chunk:
                break
            if not isinstance(chunk, bytes):
                raise TypeError("binary stream read() must return bytes")
            yield chunk
        return
    for chunk in source:
        if not isinstance(chunk, bytes):
            raise TypeError("input chunks must be bytes")
        if chunk:
            yield chunk


def bounded_stream_digest(
    source: BinaryIO | Iterable[bytes], *, max_bytes: int
) -> tuple[str, int]:
    """Hash a replay without publishing bytes or trusting a declared length."""
    digest = hashlib.sha256()
    size = 0
    for chunk in _chunks(source):
        size += len(chunk)
        if size > max_bytes:
            raise BlobTooLargeError("Document exceeds the configured intake size limit")
        digest.update(chunk)
    return digest.hexdigest(), size


def _file_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_COPY_CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _sync_directory(path: Path) -> None:
    """Persist a rename's directory entry on platforms that support it."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class SpaceStorage:
    """One space's immutable sha256-addressed blobs and atomic per-version
    manifests. New files go to :func:`writes_folder` (the space's own folder
    once Spaces is enforced, the root before); reads look in every place the
    file can be (:func:`blob_rels`). Made by
    :meth:`ContentAddressedStorage.for_space` only."""

    def __init__(self, install: ContentAddressedStorage, tenant_id: str) -> None:
        self.tenant_id = str(tenant_id).strip()
        folder = writes_folder(self.tenant_id)
        self.install = install
        self.root = install.root / folder if folder else install.root
        self._lock = install._lock

    def blob_path(self, *, kind: str, sha256: str) -> Path:
        """Where a blob of this space is written now."""
        normalized_kind = _validate_kind(kind)
        digest = _validate_sha256(sha256)
        return self.root / normalized_kind / "sha256" / digest[:2] / digest[2:4] / digest

    def locate_blob(self, *, kind: str, sha256: str) -> Path:
        """Where to read a blob: the first of the space's folder and the root
        that holds it (the path it is written at when neither does)."""
        for rel in blob_rels(self.tenant_id, kind, sha256):
            candidate = self.install.root / rel
            if candidate.is_file():
                return candidate
        return self.blob_path(kind=kind, sha256=sha256)

    def manifest_path(self, *, document_id: DocumentId, version_id: VersionId) -> Path:
        """Where a manifest of this space is written now."""
        return self.root / "manifests" / str(DocumentId(document_id)) / f"{VersionId(version_id)}.json"

    def locate_manifest(self, *, document_id: DocumentId, version_id: VersionId) -> Path:
        """Where to read a manifest (as :meth:`locate_blob`)."""
        for rel in manifest_rels(self.tenant_id, str(DocumentId(document_id)), str(VersionId(version_id))):
            candidate = self.install.root / rel
            if candidate.is_file():
                return candidate
        return self.manifest_path(document_id=document_id, version_id=version_id)

    def put_stream(
        self,
        source: BinaryIO | Iterable[bytes],
        *,
        kind: str,
        max_bytes: int,
        expected_sha256: str | None = None,
        tenant_id: str | None = None,
        repository: _QuotaRepository | None = None,
        tenant_quota_bytes: int | None = None,
        expected_byte_size: int | None = None,
    ) -> StoredBlob:
        """Stream, limit, hash, verify, and atomically promote immutable content."""
        normalized_kind = _validate_kind(kind)
        if isinstance(max_bytes, bool) or int(max_bytes) <= 0:
            raise ValueError("max_bytes must be a positive integer")
        byte_limit = int(max_bytes)
        if expected_byte_size is not None and (
            isinstance(expected_byte_size, bool) or not isinstance(expected_byte_size, int)
            or not 0 <= expected_byte_size <= byte_limit
        ):
            raise ValueError("expected_byte_size must be within the intake limit")
        expected = _validate_sha256(expected_sha256) if expected_sha256 is not None else None
        if tenant_id is not None and str(tenant_id).strip() != self.tenant_id:
            # A space's store writes its own space's files only.
            raise ValueError("tenant_id names another space than this store's")
        quota_enabled = repository is not None or tenant_id is not None or tenant_quota_bytes is not None
        if quota_enabled and (
            repository is None
            or tenant_id is None
            or not str(tenant_id).strip()
            or tenant_quota_bytes is None
            or isinstance(tenant_quota_bytes, bool)
            or int(tenant_quota_bytes) <= 0
        ):
            raise ValueError(
                "repository, non-empty tenant_id, and positive tenant_quota_bytes "
                "must be supplied together"
            )

        staging_dir = self.root / normalized_kind / "sha256"
        staging_dir.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            descriptor, temp_name = tempfile.mkstemp(prefix=".incoming-", dir=staging_dir)
            temp_path = Path(temp_name)
            digest = hashlib.sha256()
            total = 0
            with os.fdopen(descriptor, "wb") as handle:
                for chunk in _chunks(source):
                    total += len(chunk)
                    if total > byte_limit:
                        raise BlobTooLargeError(
                            f"document stream exceeds the {byte_limit}-byte intake limit"
                        )
                    if expected_byte_size is not None and total > expected_byte_size:
                        raise BlobLengthError("Document length does not match the declared length")
                    handle.write(chunk)
                    digest.update(chunk)
                handle.flush()
                os.fsync(handle.fileno())

            if expected_byte_size is not None and total != expected_byte_size:
                raise BlobLengthError("Document length does not match the declared length")

            computed = digest.hexdigest()
            if expected is not None and computed != expected:
                raise BlobChecksumError(
                    f"checksum mismatch: expected {expected}, computed {computed}"
                )
            verified_digest, verified_size = _file_digest(temp_path)
            if verified_digest != computed or verified_size != total:
                raise BlobChecksumError("staged blob failed post-write checksum verification")

            if repository is not None and tenant_id is not None and tenant_quota_bytes is not None:
                referenced = repository.tenant_referenced_blob_bytes(tenant_id=tenant_id)
                already_referenced = repository.tenant_references_sha256(
                    tenant_id=tenant_id,
                    sha256=computed,
                    storage_kind=normalized_kind,
                )
                prospective = referenced if already_referenced else referenced + total
                if prospective > int(tenant_quota_bytes):
                    raise StorageQuotaExceeded(
                        f"tenant blob quota exceeded: {prospective} > {tenant_quota_bytes}"
                    )

            target = self.blob_path(kind=normalized_kind, sha256=computed)
            target.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                if target.exists():
                    existing_digest, existing_size = _file_digest(target)
                    if existing_digest != computed or existing_size != total:
                        # The blob's absolute path is the operator's to find
                        # (logged); the upload's answer names its digest only.
                        logger.error("[documents] immutable blob is corrupt: %s", target)
                        raise BlobChecksumError(
                            f"existing immutable blob is corrupt (sha256 {computed[:16]})"
                        )
                    # GC uses mtime as an additional grace-period backstop.
                    # Refresh it when immutable content is deduplicated so a
                    # newly published reference cannot look stale.
                    os.utime(target, None)
                    temp_path.unlink()
                    temp_path = None
                    return StoredBlob(computed, total, normalized_kind, target, True)

                os.replace(temp_path, target)
                temp_path = None
                _sync_directory(target.parent)
                promoted_digest, promoted_size = _file_digest(target)
                if promoted_digest != computed or promoted_size != total:
                    try:
                        target.unlink()
                    except OSError:
                        logger.exception(
                            "[documents.storage] Failed to remove corrupt promoted blob %s",
                            target,
                        )
                    raise BlobChecksumError("promoted blob failed checksum verification")
            return StoredBlob(computed, total, normalized_kind, target, False)
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning(
                        "[documents.storage] Failed to clean staging file %s",
                        temp_path,
                        exc_info=True,
                    )

    def verify_blob(self, *, kind: str, sha256: str) -> bool:
        """Verify that an addressed blob exists and matches its path checksum."""
        target = self.locate_blob(kind=kind, sha256=sha256)
        if not target.is_file():
            return False
        actual, _ = _file_digest(target)
        return actual == sha256

    def write_manifest(
        self,
        *,
        document_id: DocumentId,
        version_id: VersionId,
        manifest: Mapping[str, Any],
        attempt: tuple[str, int] | None = None,
    ) -> Path:
        """Atomically write deterministic JSON for one document version.

        *attempt* ``(job id, attempt)``: written STAGED for that attempt of
        that job (:func:`_staged_manifest_name`), where no reader of the
        document looks; :meth:`publish_staged_manifest` makes it the
        version's manifest once the job is ready. Without, the version's
        manifest itself.
        """
        doc_id = DocumentId(document_id)
        ver_id = VersionId(version_id)
        try:
            payload = json.dumps(
                dict(manifest),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError("manifest must be a JSON-serializable object") from exc

        manifest_dir = self.root / "manifests" / str(doc_id)
        manifest_dir.mkdir(parents=True, exist_ok=True)
        name = f"{ver_id}.json" if attempt is None else _staged_manifest_name(ver_id, *attempt)
        target = manifest_dir / name
        temp_path = _durable_temp(manifest_dir, payload)
        try:
            with self._lock:
                os.replace(temp_path, target)
                temp_path = None
                _sync_directory(target.parent)
            return target
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def read_manifest(
        self,
        *,
        document_id: DocumentId,
        version_id: VersionId,
    ) -> dict[str, Any] | None:
        """Read a validated manifest path, returning ``None`` when absent."""
        target = self.locate_manifest(document_id=document_id, version_id=version_id)
        if not target.is_file():
            return None
        return _manifest_object(target)

    def staged_manifests(
        self, *, document_id: DocumentId, version_id: VersionId, strict: bool = False,
    ) -> list[tuple[str, int, Path]]:
        """``(job id, attempt, path)`` of every staged manifest of a version,
        in each place its manifest can be: the folder's own files only, never
        one a link or a junction leads to (``real_paths.own_files``).

        *strict* (what a decision on evidence asks, recheck 6 B3): every
        place is listed COMPLETELY or :class:`StorageUncertain` is raised --
        a folder that is not there is listed (nothing in it); one whose state
        cannot be read, that cannot be listed, or whose listing fails part
        way is not. Without *strict* such a place is passed over (reads that
        retry anyway)."""
        from kazma_core.workspace.real_paths import own_files

        prefix = f"{VersionId(version_id)}."
        found: list[tuple[str, int, Path]] = []
        for rel in manifest_rels(self.tenant_id, str(DocumentId(document_id)), str(VersionId(version_id))):
            folder = (self.install.root / rel).parent
            if strict:
                if not _folder_present(folder):
                    continue
            elif not folder.is_dir():
                continue
            try:
                entries = list(own_files(folder, keep=lambda path: path.name.startswith(prefix)))
            except OSError as exc:
                if strict:
                    raise StorageUncertain(f"a manifest folder could not be listed ({type(exc).__name__})") from exc
                continue
            for path in entries:
                parsed = parse_staged_manifest_name(path.name)
                if parsed is not None:
                    found.append((parsed[1], parsed[2], path))
        return found

    def in_place_manifests(
        self, *, document_id: DocumentId, version_id: VersionId,
    ) -> list[tuple[Path, bytes]]:
        """``(path, bytes)`` of the version's own manifest in EVERY place it
        can be (:func:`manifest_rels`), each read completely -- the evidence
        rule's lookup (recheck 6, B3). A place with no file there holds none;
        one that cannot be read (refused, not a file, failing part way)
        raises :class:`StorageUncertain`: it is never taken as absent."""
        found: list[tuple[Path, bytes]] = []
        for rel in manifest_rels(self.tenant_id, str(DocumentId(document_id)), str(VersionId(version_id))):
            path = self.install.root / rel
            try:
                found.append((path, path.read_bytes()))
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as exc:
                raise StorageUncertain(f"a manifest could not be read ({type(exc).__name__})") from exc
        return found

    def _staged_for(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, attempt: int,
    ) -> tuple[int, Path] | None:
        """``(attempt, path)`` of the staged manifest of *job_id* a stage of
        its *attempt* reads: its own, or an earlier attempt's when a later
        stage is retried. A later attempt's is never read (a writer that
        lost its lease). Never what a publication reads: that is the
        recorded attempt exactly (:meth:`_staged_at`)."""
        mine = [(n, path) for job, n, path in self.staged_manifests(document_id=document_id, version_id=version_id)
                if job == str(job_id) and n <= int(attempt)]
        return max(mine, key=lambda item: item[0]) if mine else None

    def _staged_at(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, attempt: int,
    ) -> Path | None:
        """The staged manifest of exactly that attempt of *job_id*, or None:
        what a publication moves (the recorded attempt). An older draft is
        never considered in its place (recheck 3, Y2)."""
        found = [path for job, n, path in self.staged_manifests(document_id=document_id, version_id=version_id)
                 if job == str(job_id) and n == int(attempt)]
        return found[0] if found else None

    def read_staged_manifest(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, attempt: int,
    ) -> dict[str, Any] | None:
        """What :meth:`_staged_for` names, or None."""
        chosen = self._staged_for(document_id=document_id, version_id=version_id, job_id=job_id, attempt=attempt)
        return _manifest_object(chosen[1]) if chosen is not None else None

    def staged_parse(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, attempt: int,
    ) -> tuple[int, bytes] | None:
        """``(attempt, bytes)`` of what :meth:`_staged_for` names: what a
        verification reads, and records (``PublishedParse``); None when there
        is none."""
        chosen = self._staged_for(document_id=document_id, version_id=version_id, job_id=job_id, attempt=attempt)
        if chosen is None:
            return None
        try:
            return chosen[0], chosen[1].read_bytes()
        except FileNotFoundError:
            return None

    def recorded_manifest(
        self, *, document_id: DocumentId, version_id: VersionId, publication: PublishedParse,
    ) -> tuple[Path, bytes] | None:
        """``(path, bytes)`` of the version's manifest in the first of its
        places (:func:`manifest_rels`) whose bytes are the recorded ones, or
        None: a manifest is the version's only by its record (recheck 3)."""
        for rel in manifest_rels(self.tenant_id, str(DocumentId(document_id)), str(VersionId(version_id))):
            path = self.install.root / rel
            try:
                data = path.read_bytes()
            except (FileNotFoundError, NotADirectoryError):
                continue
            if publication.holds(data):
                return path, data
        return None

    def publish_staged_manifest(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, publication: PublishedParse,
    ) -> bool:
        """Make the recorded parse of *job_id* the version's manifest once its
        job is ready. True when the version has its recorded manifest. Only
        ``ingestion._settle_publication`` calls it -- the worker after the
        ready transition, a first read, the upgrade -- under the document's
        publication lock and after reading the record again, so only the
        version's authoritative job is ever moved into place (recheck 5).

        * Only the record is published (recheck 3, the first limit): the
          staged file of exactly the recorded attempt, and only when its
          bytes hash to the recorded digest -- a different whole parse of the
          same version, put there after the verification, is not it. The
          bytes are read once, checked (also by the manifest rule,
          ``models.checked_manifest``) and those bytes are written. A staged
          file that fails is set aside and ``ManifestDamaged`` is raised; no
          older attempt is ever considered instead (Y2): the version needs
          its job run again.
        * A parse recorded in place (*publication.attempt* None, an older
          build's) has nothing to move.
        * Idempotent (X7): a publisher that finds the staged parse gone --
          another reader, or the worker, moved it -- answers whether the
          version holds the recorded bytes now. The move is made under the
          store's lock, once.
        * The staged file is the evidence of the record and is NOT consumed
          here (recheck 8, R8-3): the bytes are written in place beside it.
          A record written in the same transaction (the upgrade's, on the
          Postgres queue) can still roll back after the move; with the stage
          gone the next read took whatever then stood in place as an older
          build's parse. The caller retires the stage only once the record
          is committed (:meth:`retire_published_stages`).
        """
        from .models import ManifestDamaged, checked_manifest

        doc_id, ver_id = DocumentId(document_id), VersionId(version_id)

        def done() -> bool:
            return self.recorded_manifest(document_id=doc_id, version_id=ver_id, publication=publication) is not None

        if publication.attempt is None:
            return done()
        source = self._staged_at(document_id=doc_id, version_id=ver_id, job_id=job_id, attempt=publication.attempt)
        if source is None:
            return done()
        target = source.parent / f"{ver_id}.json"
        try:
            data = source.read_bytes()
        except FileNotFoundError:
            return done()
        try:
            checked_manifest(data, document_id=doc_id, version_id=ver_id, sha256=publication.sha256)
        except ManifestDamaged:
            with self._lock:
                _set_aside(source)
            raise
        temp_path = _durable_temp(source.parent, data)
        try:
            with self._lock:
                if not source.is_file():
                    return done()  # published by another, meanwhile
                os.replace(temp_path, target)
                temp_path = None
                _sync_directory(target.parent)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return True

    def retire_published_stages(
        self, *, document_id: DocumentId, version_id: VersionId, job_id: str, publication: PublishedParse,
    ) -> int:
        """Once the record that published them is COMMITTED (recheck 8,
        R8-3): remove *job_id*'s staged parse of the recorded attempt -- only
        when its bytes are the recorded ones and the version's manifest holds
        them too -- and the job's other attempts (drafts nobody verified).
        Another job's staged parse is its own (garbage collection asks its
        job). Nothing is removed while the version's manifest does not hold
        the record: the stage is still what the next read publishes. Returns
        how many were removed; one that could not be is left for garbage
        collection, which removes the same files by the same rule."""
        if publication.attempt is None:
            return 0
        doc_id, ver_id = DocumentId(document_id), VersionId(version_id)
        if self.recorded_manifest(document_id=doc_id, version_id=ver_id, publication=publication) is None:
            return 0
        removed = 0
        for job, n, path in self.staged_manifests(document_id=doc_id, version_id=ver_id):
            if job != str(job_id):
                continue
            try:
                if n == publication.attempt and not publication.holds(path.read_bytes()):
                    continue  # not the recorded bytes: not this record's evidence
                with self._lock:
                    path.unlink()
                removed += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.info("[documents.storage] a published staged manifest was left for garbage collection "
                            "(%s)", type(exc).__name__)
        return removed


#: How a staged manifest is named: ``<version>.<job>.<attempt>.staged.json``.
_STAGED_SUFFIX = ".staged.json"
#: A staged parse that failed its check at publication: never published,
#: swept by garbage collection after its grace period like any leftover.
_SET_ASIDE_SUFFIX = ".damaged.json"


def _folder_present(folder: Path) -> bool:
    """Whether *folder* is there to be listed: False only when it is
    positively absent (nothing at its path, or a part of its path is a
    file); a folder whose state cannot be read raises
    :class:`StorageUncertain` (``Path.is_dir`` answers False for both)."""
    try:
        info = os.stat(folder)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        raise StorageUncertain(f"a manifest folder could not be read ({type(exc).__name__})") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise StorageUncertain("a manifest folder's place holds something that is not a folder")
    return True


def _set_aside(staged: Path) -> None:
    """Rename a staged parse that failed its check out of the staged names,
    so no reader publishes it; said by the caller."""
    try:
        staged.replace(staged.with_name(staged.name[: -len(_STAGED_SUFFIX)] + _SET_ASIDE_SUFFIX))
    except FileNotFoundError:
        return  # set aside or published by another, meanwhile


def _durable_temp(folder: Path, payload: bytes) -> Path:
    """*payload* written and synced to a new temporary file in *folder* (to
    be renamed into place); removed again if the write fails. What was
    written is checked (recheck 9, the failure matrix): a write that took
    part of the bytes and said so without raising put a truncated parse in
    place as the version's manifest."""
    descriptor, temp_name = tempfile.mkstemp(prefix=".manifest-", dir=folder)
    temp_path = Path(temp_name)
    written = False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            if handle.write(payload) != len(payload):
                raise OSError("a manifest's write took part of its bytes")
            handle.flush()
            os.fsync(handle.fileno())
        if temp_path.stat().st_size != len(payload):
            raise OSError("a manifest's temporary file does not hold what was written")
        written = True
    finally:
        if not written:
            temp_path.unlink(missing_ok=True)
    return temp_path


def _staged_manifest_name(version_id: Any, job_id: Any, attempt: int) -> str:
    """The file name of one attempt's staged manifest (beside the version's)."""
    return f"{_path_part(version_id)}.{_path_part(job_id)}.{int(attempt)}{_STAGED_SUFFIX}"


def parse_staged_manifest_name(name: str) -> tuple[str, str, int] | None:
    """``(version, job, attempt)`` of a staged manifest's file name, or None."""
    if not name.endswith(_STAGED_SUFFIX):
        return None
    parts = name[: -len(_STAGED_SUFFIX)].split(".")
    if len(parts) != 3 or not parts[2].isdigit():
        return None
    return parts[0], parts[1], int(parts[2])


def _manifest_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("stored manifest is not a JSON object")
    return value


class ContentAddressedStorage:
    """The install's document content store: a root folder holding each
    space's own (:class:`SpaceStorage`, :func:`space_folder`).

    Nothing here reads or writes a space's content: ask :meth:`for_space`.
    It knows which tenants' files the copy has put in their space's folder
    (``documents.space_files``; a record, read by nothing that decides where
    a file is: reads look in every place).
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._moved: frozenset[str] | None = None

    def for_space(self, tenant_id: str) -> SpaceStorage:
        """The store of one space (a document's tenant)."""
        return SpaceStorage(self, tenant_id)

    def journal_path(self) -> Path:
        return self.root / SPACE_FILES_JOURNAL

    def moved_tenants(self) -> frozenset[str]:
        """Tenants whose files are in their space's folder: read from the
        journal once, then kept current by :meth:`note_moved`."""
        moved = self._moved
        if moved is None:
            moved = frozenset(_read_journal(self.journal_path()).get("moved") or ())
            self._moved = moved
        return moved

    def note_moved(self, tenant_id: str) -> None:
        """This process saw *tenant_id*'s files copied into its folder."""
        self._moved = self.moved_tenants() | {str(tenant_id)}


def _read_journal(path: Path) -> dict[str, Any]:
    """The space-files journal; an absent or unreadable one is empty (the
    copy then checks every tenant again: the safe side)."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("[documents.storage] the space-files journal could not be read", exc_info=True)
        return {}
    return value if isinstance(value, dict) else {}
