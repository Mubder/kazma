"""A backup counts a version's parse only when it is whole and its own.

Recheck 2 (X5, critical; D11's remainder): the copy rule checked a manifest's
IR only when the manifest carried its digest, so a ready version's manifest
replaced by ``{}`` (or emptied, or swapped for another version's) was copied
as intact. Both backends then verified the backup, offline too, and
retention removed the last backup that held the verified parse. Now one rule
(``models.checked_manifest`` through ``backup._object_damage``) holds for the
copy, the offline verification of both backends, a restore and a migration
import: a manifest is a JSON object whose IR reads, matches the digest it
carries, and names the document and version its place names. An empty one
is damaged; a backup that holds one never verifies, so it never displaces a
good one, and an older backup that copied one stops verifying.

D5: a mixed backup (SQLite catalog beside a Postgres queue) whose inventory
lost the queue's ready versions or promotions verified offline with a ready
document's manifest missing. Such a backup is unverifiable now (fail closed).

Postgres is played by the stand-in connection of
``tests/test_document_backup_digests.py`` (no server, no ``pg_dump``).

Negative controls: an intact store backs up and prunes on both backends; the
product's own manifest is intact; a fresh mixed backup with its inventory
verifies.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.storage import legacy_manifest_rel, manifest_rel

from tests.test_document_backup_digests import DOC, VER, _age, _dump, _manifest, pg_store  # noqa: F401
from tests.test_document_backup_ready_and_spaces import _mixed
from tests.test_document_parse_published_when_ready import TENANT, _queued, _run, svc  # noqa: F401

OTHER_VER = "33333333-3333-4333-8333-333333333333"

#: What a ready version's manifest can be damaged into, each said by its rule.
DAMAGE = {
    "empty_object": lambda doc, ver: "{}",
    "zero_length": lambda doc, ver: "",
    "no_digest": lambda doc, ver: json.dumps({k: v for k, v in _manifest(doc, ver, "3 March").items()
                                               if k != "ir_sha256"}),
    "another_versions": lambda doc, ver: json.dumps(_manifest(doc, OTHER_VER, "3 March")),
}


# ── the rule ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("damage", sorted(DAMAGE))
def test_a_manifest_that_is_not_whole_or_not_its_own_is_not_intact(tmp_path, damage):
    rel = legacy_manifest_rel(DOC, VER)
    src = tmp_path / "src" / rel
    src.parent.mkdir(parents=True)
    src.write_text(DAMAGE[damage](DOC, VER), encoding="utf-8")
    assert backup.copy_object(src, tmp_path / "copy" / rel, rel)[1] is False


def test_control_the_products_manifest_is_intact(tmp_path):
    rel = legacy_manifest_rel(DOC, VER)
    src = tmp_path / "src" / rel
    src.parent.mkdir(parents=True)
    src.write_text(json.dumps(_manifest(DOC, VER, "3 March")), encoding="utf-8")
    assert backup.copy_object(src, tmp_path / "copy" / rel, rel)[1] is True


# ── SQLite catalog, a real parse run to ready ───────────────────────────────


def _ready_run(svc):
    record, job = _queued(svc)
    _run(svc)
    manifest = svc.storage.for_space(TENANT).locate_manifest(document_id=record.id, version_id=job.version_id)
    assert manifest.is_file() and "ir_sha256" in json.loads(manifest.read_text(encoding="utf-8"))
    return record, job, manifest


def _take(svc, dest):
    return backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)


@pytest.mark.parametrize("damage", sorted(DAMAGE))
def test_sqlite_a_damaged_ready_manifest_never_displaces_the_good_backup(svc, tmp_path, damage):
    record, job, manifest = _ready_run(svc)
    dest = tmp_path / "backups"
    good = _take(svc, dest)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    manifest.write_text(DAMAGE[damage](str(record.id), str(job.version_id)), encoding="utf-8")
    bad = _take(svc, dest)
    assert bad["ok"] is False, bad
    rel = manifest_rel(TENANT, record.id, job.version_id)
    assert rel in bad["verification"]["corrupt"], bad["verification"]
    assert Path(good["path"]).is_dir(), "retention removed the last good backup"
    assert backup.verify_document_backup(backup_dir=good["path"])["ok"]
    assert not backup.verify_document_backup(backup_dir=bad["path"])["ok"]


def test_sqlite_control_an_intact_ready_store_backs_up_and_prunes(svc, tmp_path):
    _ready_run(svc)
    dest = tmp_path / "backups"
    first = _take(svc, dest)
    _age(Path(first["path"]), 3600)
    second = _take(svc, dest)
    assert first["ok"] and second["ok"], (first, second)
    assert not Path(first["path"]).exists()


def test_sqlite_an_older_backup_that_copied_an_empty_manifest_no_longer_verifies(svc, tmp_path):
    """What 1ee331095 wrote for X5: the empty copy, recorded by its own
    digest. Verified again from the backup alone, it fails."""
    record, job, _manifest_path = _ready_run(svc)
    report = _take(svc, tmp_path / "backups")
    folder = Path(report["path"])
    rel = manifest_rel(TENANT, record.id, job.version_id)
    (folder / rel).write_text("{}", encoding="utf-8")
    stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    stored["checksums"][rel] = hashlib.sha256(b"{}").hexdigest()
    stored["damaged_at_backup"] = []
    (folder / "manifest.json").write_text(json.dumps(stored), encoding="utf-8")
    result = backup.verify_document_backup(backup_dir=folder)
    assert result["ok"] is False and rel in result["corrupt"], result


# ── Postgres catalog (stand-in) ─────────────────────────────────────────────


def _pg_manifest(root: Path) -> Path:
    return root / legacy_manifest_rel(DOC, VER)


def test_postgres_an_empty_ready_manifest_never_displaces_the_good_backup(pg_store, tmp_path):
    root, _original = pg_store
    dest = tmp_path / "pg"
    dest.mkdir()
    good = backup._perform_installed_pg_backup(dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    _pg_manifest(root).write_text("{}", encoding="utf-8")
    for _ in range(2):
        bad = backup._perform_installed_pg_backup(dest, retention=1)
        assert bad["ok"] is False, bad
        assert legacy_manifest_rel(DOC, VER) in bad["verification"]["corrupt"], bad["verification"]
    assert Path(good["path"]).is_dir(), "retention removed the last good backup"
    assert backup_pg.verify_pg_document_backup(good["path"])["ok"]
    with pytest.raises(RuntimeError, match="verification"):
        backup_pg.restore_pg_document_backup(bad["path"], target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "restored", restore=lambda *a, **k: 0)


def test_postgres_an_older_backup_that_copied_an_empty_manifest_no_longer_verifies(pg_store, tmp_path):
    root, _original = pg_store
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path, dump=_dump)
    assert report["ok"], report
    folder = Path(report["path"])
    rel = legacy_manifest_rel(DOC, VER)
    (folder / rel).write_bytes(b"")
    stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    stored["checksums"][rel] = hashlib.sha256(b"").hexdigest()
    (folder / "manifest.json").write_text(json.dumps(stored), encoding="utf-8")
    result = backup_pg.verify_pg_document_backup(folder)
    assert result["ok"] is False and rel in result["corrupt"], result
    with pytest.raises(RuntimeError, match="verification"):
        backup_pg.restore_pg_document_backup(folder, target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "restored", restore=lambda *a, **k: 0)
    assert not (tmp_path / "restored" / rel).exists()


def test_postgres_control_an_intact_store_backs_up_and_prunes(pg_store, tmp_path):
    dest = tmp_path / "pg"
    dest.mkdir()
    first = backup._perform_installed_pg_backup(dest, retention=1)
    _age(Path(first["path"]), 3600)
    second = backup._perform_installed_pg_backup(dest, retention=1)
    assert first["ok"] and second["ok"], (first, second)
    assert not Path(first["path"]).exists()


def test_a_restore_refuses_a_manifest_damaged_after_it_was_verified(pg_store, tmp_path, monkeypatch):
    """Verified, then emptied before it is put back: the copy says so."""
    root, _original = pg_store
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path / "b", dump=_dump)
    assert report["ok"], report
    folder = Path(report["path"])
    rel = legacy_manifest_rel(DOC, VER)
    real_verify = backup_pg.verify_pg_document_backup

    def verified_then_emptied(path):
        result = real_verify(path)
        (folder / rel).write_text("{}", encoding="utf-8")
        return result

    monkeypatch.setattr(backup_pg, "verify_pg_document_backup", verified_then_emptied)
    with pytest.raises(RuntimeError, match="does not match"):
        backup_pg.restore_pg_document_backup(folder, target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "restored", restore=lambda *a, **k: 0)


def test_a_migration_import_refuses_an_empty_manifest(tmp_path, monkeypatch):
    from kazma_core.migration import importer

    staging = tmp_path / "staging"
    rel = legacy_manifest_rel(DOC, VER)
    file = staging / "document-store" / rel
    file.parent.mkdir(parents=True)
    file.write_text("{}", encoding="utf-8")
    target = tmp_path / "target"
    monkeypatch.setattr("kazma_core.documents.backup.installed_document_backends", lambda: ("postgres", "postgres"))
    monkeypatch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: target)
    with pytest.raises(RuntimeError, match="do not match"):
        importer._restore_document_store(staging, staging / "data", object(), lambda *_: None)
    assert not (target / rel).exists()


# ── a mixed backup without its queue's inventory (D5) ──────────────────────


@pytest.mark.parametrize("keep_manifest", [False, True])
@pytest.mark.parametrize("lost", ["ready_versions", "promoted_versions"])
def test_mixed_backup_without_its_queue_inventory_is_unverifiable(svc, tmp_path, monkeypatch, keep_manifest, lost):
    _mixed(svc, monkeypatch, keep_manifest=keep_manifest)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"] is keep_manifest, report
    path = Path(report["path"]) / "manifest.json"
    inventory = json.loads(path.read_text(encoding="utf-8"))
    assert inventory["jobs_backend"] == "postgres" and inventory.pop(lost) is not None
    path.write_text(json.dumps(inventory), encoding="utf-8")
    verified = backup.verify_document_backup(backup_dir=report["path"])
    assert verified["ok"] is False, verified
    assert "queue_inventory_missing" in verified["invalid_inventory"], verified


def test_mixed_backup_control_with_its_inventory_verifies(svc, tmp_path, monkeypatch):
    _mixed(svc, monkeypatch, keep_manifest=True)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"], report
    assert backup.verify_document_backup(backup_dir=report["path"])["ok"]
