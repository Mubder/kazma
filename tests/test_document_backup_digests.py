"""A document backup verifies each stored file against the catalog's digest.

The Postgres backup took the checksum of a blob from the backup's own copy
and verified the copy against it, so an original already damaged on disk
(a flipped bit under an unchanged name and row) passed. Enough such runs
and retention removed the last backup that still held the good bytes. The
SQLite backup recorded the catalog's digest for blobs but hashed its copy of
each version manifest the same way.

Now every copy of the store (both backups, and the migration export and
import, through ``backup.copy_object``) checks a blob against the digest it
is named by and a manifest against the IR digest it carries; a backup with a
damaged file never verifies, so retention keeps the older good one. A
backup an older build recorded with its copy's digest fails verification too.

Postgres is played by a stand-in connection that answers the snapshot's
reference queries (no server, no ``pg_dump``): what is tested is how the
files are copied, recorded and verified.

Negative controls: the copy's own digest (the old rule) records the damaged
original as good; an intact store still backs up and prunes.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.models import (
    BlockType,
    DocumentBlock,
    DocumentIR,
    DocumentPage,
    Provenance,
    ir_digest,
)
from kazma_core.documents.storage import blob_digest, legacy_blob_rel, legacy_manifest_rel

from tests._documents_seed import seed_document, seeded_service

TENANT = "default"
DOC = "11111111-1111-4111-8111-111111111111"
VER = "22222222-2222-4222-8222-222222222222"


def _flip(path: Path) -> None:
    """A bit flipped on disk: same name, same size, same row."""
    data = bytearray(path.read_bytes())
    data[0] ^= 0x01
    os.chmod(path, 0o644)
    path.write_bytes(bytes(data))


def _manifest(doc: str, ver: str, text: str) -> dict:
    ir = DocumentIR(
        document_id=doc, version_id=ver,
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, text),)),),
        provenance=Provenance(source="note.txt", parser="test", parser_version="1"),
    )
    return {"policy_revision": "test", "ir": ir.to_dict(), "ir_sha256": ir_digest(ir)}


def _age(folder: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(folder, (then, then))


# ── the one rule: a blob by its name, a manifest by its own IR digest ──────


def test_a_copy_of_a_damaged_blob_is_not_intact(tmp_path):
    body = b"original bytes"
    sha = hashlib.sha256(body).hexdigest()
    rel = legacy_blob_rel("originals", sha)
    assert blob_digest(rel) == sha and blob_digest(f"spaces/acme/{rel}") == sha
    assert blob_digest("manifests/d/v.json") is None and blob_digest("documents.db") is None
    src = tmp_path / "src" / rel
    src.parent.mkdir(parents=True)
    src.write_bytes(body)
    assert backup.copy_object(src, tmp_path / "a" / rel, rel) == (sha, True)
    _flip(src)
    digest, intact = backup.copy_object(src, tmp_path / "b" / rel, rel)
    assert not intact
    # Negative control: the copy's own digest (the old rule) matches the copy.
    assert digest == hashlib.sha256((tmp_path / "b" / rel).read_bytes()).hexdigest()


def test_a_manifest_that_does_not_match_its_ir_digest_is_not_intact(tmp_path):
    rel = legacy_manifest_rel(DOC, VER)
    src = tmp_path / "src" / rel
    src.parent.mkdir(parents=True)
    manifest = _manifest(DOC, VER, "Deadline: 3 March")
    src.write_text(json.dumps(manifest), encoding="utf-8")
    assert backup.copy_object(src, tmp_path / "a" / rel, rel)[1] is True
    src.write_text(json.dumps(manifest).replace("3 March", "8 March"), encoding="utf-8")
    assert backup.copy_object(src, tmp_path / "b" / rel, rel)[1] is False
    src.write_text("{not json", encoding="utf-8")
    assert backup.copy_object(src, tmp_path / "c" / rel, rel)[1] is False


# ── SQLite catalog ──────────────────────────────────────────────────────────


@pytest.fixture
def svc(tmp_path):
    service = seeded_service(tmp_path / "store")
    try:
        yield service
    finally:
        service.close()


def _ready(svc) -> tuple[Path, Path]:
    """A ready document: its original and its published manifest (the one
    its ready transition recorded; a different one in its place is damaged)."""
    seeded = seed_document(svc, tenant_id=TENANT, owner="owner", marker="Deadline: 3 March")
    root = svc.storage.root
    return root / legacy_blob_rel("originals", seeded.sha256), root / legacy_manifest_rel(
        seeded.document_id, seeded.version_id)


@pytest.mark.parametrize("damage", ["original", "manifest"])
def test_sqlite_a_damaged_file_fails_the_backup_and_the_good_one_is_kept(svc, tmp_path, damage):
    original, manifest = _ready(svc)
    dest = tmp_path / "backups"
    good = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    if damage == "original":
        _flip(original)
    else:
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("3 March", "8 March"),
                            encoding="utf-8")
    bad = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert bad["ok"] is False
    assert bad["verification"]["corrupt"], bad["verification"]
    # The older backup, the only one with the good bytes, is still there.
    assert Path(good["path"]).is_dir()
    assert backup.verify_document_backup(backup_dir=good["path"])["ok"]
    assert not backup.verify_document_backup(backup_dir=bad["path"])["ok"]
    # A third run with the damage still there keeps it too.
    again = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert again["ok"] is False and Path(good["path"]).is_dir()


def test_sqlite_control_an_intact_store_backs_up_and_prunes(svc, tmp_path):
    _ready(svc)
    dest = tmp_path / "backups"
    first = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    _age(Path(first["path"]), 3600)
    second = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert first["ok"] and second["ok"]
    assert not Path(first["path"]).exists()  # retention still works


# ── Postgres catalog (a stand-in connection) ────────────────────────────────


class _Cursor:
    rowcount = 0

    def __init__(self, refs: dict) -> None:
        self._refs = refs
        self._sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._sql = sql

    def fetchone(self):
        if "pg_export_snapshot" in self._sql:
            return {"id": "00000003-1", "at": datetime.now(UTC), "lsn": "0/1"}
        if "pg_try_advisory_lock" in self._sql:
            return {"locked": True}  # a restore's hold on its target database
        if "current_database" in self._sql:
            return {"name": "stand-in", "oid": 1, "port": 5432}
        if "pg_backend_pid" in self._sql:
            return {"pid": 1}
        if "to_regclass" in self._sql:
            return {"reg": None}  # no table rows counted: the dump is a stand-in
        if "information_schema" in self._sql:
            return {"n": 0}  # an empty target
        raise AssertionError(self._sql)

    def fetchall(self):
        sql = self._sql
        if "pg_catalog.pg_class" in sql:
            return []  # the document tables of a restore's target: none in a stand-in
        if "source_sha256 AS sha" in sql:
            return self._refs["promoted"]
        if "storage_kind AS kind" in sql:
            return self._refs["blobs"]
        if "j.state = 'ready'" in sql:
            return self._refs["manifests"]
        if "v.id AS ver" in sql:
            return self._refs["manifests"]
        if "SELECT table_name FROM information_schema.tables" in sql:
            return []  # the document tables a failed restore made: none in a stand-in
        raise AssertionError(sql)


class _Connection:
    closed = False
    isolation_level = None
    read_only = False

    def __init__(self, refs: dict) -> None:
        self._refs = refs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor(self._refs)

    def execute(self, sql, params=None):
        cur = _Cursor(self._refs)
        cur.execute(sql, params)
        return cur

    def rollback(self):
        return None

    def commit(self):
        return None

    def close(self):
        return None


def _dump(_dsn, path, **_kwargs):
    path.write_bytes(b"PGDMP stand-in")
    return path


@pytest.fixture
def pg_store(tmp_path, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    root = tmp_path / "store"
    body = b"Contract signed; deadline 3 March."
    sha = hashlib.sha256(body).hexdigest()
    original = root / legacy_blob_rel("originals", sha)
    original.parent.mkdir(parents=True)
    original.write_bytes(body)
    manifest = root / legacy_manifest_rel(DOC, VER)
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps(_manifest(DOC, VER, "deadline 3 March")), encoding="utf-8")
    refs = {
        "promoted": [{"tenant": TENANT, "sha": sha}],
        "blobs": [{"tenant": TENANT, "sha": sha, "kind": "quarantine", "origin": "source"}],
        # The version's ready row carries the record its ready transition
        # made of the published manifest (recheck 3; without one a backup
        # cannot prove it is complete and is not verified: recheck 4, Z1).
        "manifests": [{"tenant": TENANT, "doc": DOC, "ver": VER,
                       "sha": hashlib.sha256(manifest.read_bytes()).hexdigest()}],
    }
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Connection(refs))
    monkeypatch.setattr(backup_pg, "perform_pg_document_backup",
                        _with_dump(backup_pg.perform_pg_document_backup))
    monkeypatch.setattr("kazma_core.db.backend.get_database_url", lambda: "postgresql://stand-in/db")
    monkeypatch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: root)
    return root, original


def _with_dump(perform):
    def run(**kwargs):
        kwargs.setdefault("dump", _dump)
        return perform(**kwargs)
    return run


def test_postgres_a_damaged_original_fails_the_backup_and_the_good_one_is_kept(pg_store, tmp_path):
    root, original = pg_store
    dest = tmp_path / "backups"
    dest.mkdir()
    good = backup._perform_installed_pg_backup(dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    _flip(original)
    for _ in range(3):  # "enough such runs"
        bad = backup._perform_installed_pg_backup(dest, retention=1)
        assert bad["ok"] is False, bad
        assert bad["verification"]["corrupt"], bad["verification"]
    assert Path(good["path"]).is_dir(), "retention removed the last good backup"
    assert backup_pg.verify_pg_document_backup(good["path"])["ok"]
    # The damaged backup cannot be restored.
    with pytest.raises(RuntimeError, match="verification"):
        backup_pg.restore_pg_document_backup(bad["path"], target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "restored", restore=lambda *a, **k: 0)


def test_postgres_a_backup_recorded_with_its_copys_digest_fails_verification(pg_store, tmp_path):
    """A backup an older build took of a damaged original: its manifest
    records the copy's digest, which matches the copy."""
    root, original = pg_store
    _flip(original)
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path, dump=_dump)
    folder = Path(report["path"])
    stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    rel = next(k for k in stored["checksums"] if blob_digest(k))
    stored["checksums"][rel] = hashlib.sha256((folder / rel).read_bytes()).hexdigest()
    stored["damaged_at_backup"] = []
    (folder / "manifest.json").write_text(json.dumps(stored), encoding="utf-8")
    result = backup_pg.verify_pg_document_backup(folder)
    assert result["ok"] is False and rel in result["corrupt"], result


def test_postgres_control_an_intact_store_backs_up_and_prunes(pg_store, tmp_path):
    dest = tmp_path / "backups"
    dest.mkdir()
    first = backup._perform_installed_pg_backup(dest, retention=1)
    _age(Path(first["path"]), 3600)
    second = backup._perform_installed_pg_backup(dest, retention=1)
    assert first["ok"] and second["ok"], (first, second)
    assert not Path(first["path"]).exists()


def test_a_restore_checks_each_file_as_it_is_put_back(pg_store, tmp_path, monkeypatch):
    root, _original = pg_store
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path / "b",
                                                  dump=_dump)
    assert report["ok"], report
    # Verified, then a file read back differently while it is copied.
    real = backup.copy_object

    def short_read(src, dst, rel, **kwargs):
        digest, intact = real(src, dst, rel, **kwargs)
        return ("0" * 64, intact) if blob_digest(rel) else (digest, intact)

    monkeypatch.setattr(backup_pg, "copy_object", short_read)
    with pytest.raises(RuntimeError, match="does not match its digest"):
        backup_pg.restore_pg_document_backup(report["path"], target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "restored", restore=lambda *a, **k: 0)


def test_a_migration_import_refuses_a_damaged_bundle_file(tmp_path, monkeypatch):
    from kazma_core.migration import importer

    body = b"bundle original"
    sha = hashlib.sha256(body).hexdigest()
    staging = tmp_path / "staging"
    blob = staging / "document-store" / legacy_blob_rel("originals", sha)
    blob.parent.mkdir(parents=True)
    blob.write_bytes(body)
    _flip(blob)
    target = tmp_path / "target"
    monkeypatch.setattr("kazma_core.documents.backup.installed_document_backends", lambda: ("postgres", "postgres"))
    monkeypatch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: target)
    with pytest.raises(RuntimeError, match="do not match their digest"):
        importer._restore_document_store(staging, staging / "data", object(), lambda *_: None)
    assert not (target / legacy_blob_rel("originals", sha)).exists()
