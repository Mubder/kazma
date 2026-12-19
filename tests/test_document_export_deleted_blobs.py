"""A deleted document's missing file must not fail a migrate export.

A blob still referenced by a live document stays required.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from kazma_core.documents.backup import _read_references
from kazma_core.migration.bundle import Manifest
from kazma_core.migration.exporter import _export_document_store

# Each blob is named by its digest: the export checks the bytes against it.
_LIVE = hashlib.sha256(b"live-bytes").hexdigest()
_DEAD = hashlib.sha256(b"dead-bytes").hexdigest()
_SHARED = hashlib.sha256(b"shared-bytes").hexdigest()


def _store(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    db = root / "documents.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant',
            title TEXT,
            deleted_at TEXT
        );
        CREATE TABLE document_blobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant',
            sha256 TEXT,
            storage_kind TEXT
        );
        CREATE TABLE document_versions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant',
            document_id TEXT,
            source_blob_id TEXT
        );
        CREATE TABLE document_artifacts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant',
            document_id TEXT,
            blob_id TEXT
        );
        """
    )
    conn.executemany(
        "INSERT INTO documents (id, title, deleted_at) VALUES (?, ?, ?)",
        [
            ("live-doc", "live", None),
            ("dead-doc", "deleted", "2026-08-11T00:00:00Z"),
        ],
    )
    conn.executemany(
        "INSERT INTO document_blobs (id, sha256, storage_kind) VALUES (?, ?, ?)",
        [
            ("blob-live", _LIVE, "quarantine"),
            ("blob-dead", _DEAD, "quarantine"),
            ("blob-shared", _SHARED, "originals"),
        ],
    )
    conn.executemany(
        "INSERT INTO document_versions (id, document_id, source_blob_id) VALUES (?, ?, ?)",
        [
            ("ver-live", "live-doc", "blob-live"),
            ("ver-dead", "dead-doc", "blob-dead"),
            ("ver-dead-shared", "dead-doc", "blob-shared"),
            ("ver-live-shared", "live-doc", "blob-shared"),
        ],
    )
    conn.commit()
    conn.close()
    return db


def _touch(root: Path, kind: str, sha: str, payload: bytes) -> None:
    path = root / kind / "sha256" / sha[:2] / sha[2:4] / sha
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def test_read_references_skips_deleted_documents_only(tmp_path: Path) -> None:
    db = _store(tmp_path / "store")
    refs, versions = _read_references(db)
    shas = {sha for _tenant, sha, _kind in refs}
    assert _LIVE in shas
    assert _SHARED in shas
    assert _DEAD not in shas
    pairs = {(doc, ver) for _tenant, doc, ver in versions}
    assert ("dead-doc", "ver-dead") not in pairs
    assert ("live-doc", "ver-live") in pairs


def test_export_ignores_a_missing_deleted_blob_and_rejects_a_missing_live_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "store"
    _store(root)
    _touch(root, "quarantine", _LIVE, b"live-bytes")
    _touch(root, "originals", _SHARED, b"shared-bytes")
    # The deleted document's file is gone on purpose.

    class _Cfg:
        storage_root = root

    monkeypatch.setattr(
        "kazma_core.documents.config.get_document_config",
        lambda **kwargs: _Cfg(),
    )
    staging = tmp_path / "staging"
    staging.mkdir()
    manifest = Manifest()
    _export_document_store(staging, manifest, lambda _msg: None)
    copied = manifest.table_counts["_document_store"]
    assert copied["blobs"] == 2
    assert "error" not in copied

    live_file = root / "quarantine" / "sha256" / _LIVE[:2] / _LIVE[2:4] / _LIVE
    # A live file whose bytes no longer match its digest is never exported.
    live_file.write_bytes(b"live-bytez")
    staging_damaged = tmp_path / "staging-live-damaged"
    staging_damaged.mkdir()
    with pytest.raises(RuntimeError, match="do not match their digest"):
        _export_document_store(staging_damaged, Manifest(), lambda _msg: None)
    live_file.unlink()
    staging2 = tmp_path / "staging-live-missing"
    staging2.mkdir()
    manifest2 = Manifest()
    with pytest.raises(RuntimeError, match="document store is incomplete"):
        _export_document_store(staging2, manifest2, lambda _msg: None)
