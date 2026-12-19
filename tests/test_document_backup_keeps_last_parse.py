"""A version that needs reprocessing keeps its last readable parse in the
backups until its rebuild is backed up, and a damaged parse of it never
fails a backup.

Recheck 7 proved, on the round-six rules:

* R7-3 (Medium): a version an older build made ready lost its parse in
  place; the upgrade settled it as ``no_parse`` (rightly: its source is
  stored, Retry rebuilds it). Each new backup verified -- a version settled
  as unresolved requires no file -- and at retention two the second one
  deleted both older backups, the only ones holding that version's parse.
  Being verified was taken for being a successor.
* B2 (remaining): a backup copied and checked a damaged parse in place of a
  version settled as needing reprocessing (``damaged_manifest_unreadable``
  for an empty JSON object): the backup failed for a file it does not need,
  and the identical store verified once that file was removed (SQLite and
  Postgres alike). The migration export refused such a store the same way.

The rules now: retention keeps a superseded usable backup holding the only
parse left of a version the newest verified backup carries as settled
unresolved -- the newest such holder, one per version -- until a newer
verified backup carries it otherwise (Retry published its rebuild, or the
document was deleted). A damaged parse of a version settled as unresolved is
left out of a new backup and of a migration bundle (never listed, said in
the log and in ``left_out_damaged_unresolved``); an intact one is carried,
and every file a backup lists is still checked.

Negative controls: after Retry, or once the document is deleted, the kept
backup goes at the next run; an intact parse of an unresolved version is
still carried; a backup that lists a damaged file still fails; a damaged
parse of a published version still fails the backup and the export.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.storage import legacy_manifest_rel

from tests._as_request import in_space
from tests.test_document_backup_counts_only_proven import _as_an_older_build_wrote_it, _recorded
from tests.test_document_backup_digests import DOC, VER, pg_store  # noqa: F401
from tests.test_document_backup_retention_judged import _age
from tests.test_document_legacy_publication_upgrade import _answer, _legacy_in_place, _space
from tests.test_document_legacy_upgrade_evidence import _reprocess
from tests.test_document_parse_published_when_ready import TENANT, TEXT, svc  # noqa: F401
from tests.test_document_unresolved_survives import _conflict


def _history(svc, dest: Path, count: int = 2) -> list[Path]:
    """*count* backups an older build wrote while the version's parse was
    in place, aged an hour apart: usable, holding that parse."""
    made = []
    for n in range(count):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=10)
        folder = Path(report["path"])
        _as_an_older_build_wrote_it(folder)
        _age(folder, 7200 - n * 3600)
        made.append(folder)
    assert all(backup._standing_of(backup.verify_document_backup(backup_dir=f)) == backup.USABLE for f in made)
    return made


def _holds_the_parse(folder: Path, record, job) -> bool:
    path = folder / legacy_manifest_rel(str(record.id), str(job.version_id))
    return path.is_file() and TEXT in path.read_text(encoding="utf-8")


def _save(svc, dest: Path) -> dict:
    """One verified run at retention two, after every earlier one is made a
    minute older (so each run is strictly the newest)."""
    for folder in dest.glob("document-store-*"):
        then = folder.stat().st_mtime - 60
        os.utime(folder, (then, then))
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
    assert report["ok"], report.get("verification") or report.get("error")
    return report


def _lost_parse(svc, tmp_path):
    record, job = _legacy_in_place(svc)
    dest = tmp_path / "backups"
    history = _history(svc, dest)
    assert all(_holds_the_parse(folder, record, job) for folder in history)
    _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id).unlink()
    svc.record_legacy_publications()
    need = svc.reprocessing_needed(TENANT, record.id, job.version_id)
    assert need["reason"] == "no_parse" and need["source_stored"]
    return record, job, dest, history


def test_the_last_readable_parse_of_a_version_needing_reprocessing_is_kept(svc, tmp_path):  # noqa: F811
    record, job, dest, history = _lost_parse(svc, tmp_path)
    for _n in range(4):
        report = _save(svc, dest)
        assert report["verification"]["unresolved"] == [f"{record.id}/{job.version_id}"]
        assert not _holds_the_parse(Path(report["path"]), record, job)
    # The newest backup holding the parse stays; the older copy of it goes.
    kept = [folder for folder in history if folder.is_dir()]
    assert kept == [history[-1]] and _holds_the_parse(kept[0], record, job)
    assert len(list(dest.glob("document-store-*"))) == 3


@pytest.mark.parametrize("then", ["retried", "deleted"])
def test_control_the_kept_parse_goes_once_its_rebuild_is_backed_up_or_its_document_is_deleted(
        svc, tmp_path, monkeypatch, then):  # noqa: F811
    record, job, dest, history = _lost_parse(svc, tmp_path)
    _save(svc, dest)
    _save(svc, dest)
    assert history[-1].is_dir()
    if then == "retried":
        _reprocess(svc, monkeypatch, job.id)
        assert TEXT in _answer(svc, record)
    else:
        with in_space(TENANT, "owner"):
            svc.delete_document(tenant_id=TENANT, actor_id="owner", document_id=record.id)
    _save(svc, dest)
    assert not any(folder.is_dir() for folder in history)


# ── B2: a damaged parse of a version needing reprocessing ───────────────────


def test_sqlite_a_damaged_parse_of_an_unresolved_version_is_left_out(svc, tmp_path):  # noqa: F811
    record, job = _legacy_in_place(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    place.write_bytes(b"{}")
    assert _answer(svc, record) == "not_ready"
    need = svc.reprocessing_needed(TENANT, record.id, job.version_id)
    assert need["reason"].startswith("damaged_")
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "b", retention=2)
    rel = legacy_manifest_rel(str(record.id), str(job.version_id))
    assert report["ok"], report["verification"]
    assert report["verification"]["unresolved"] == [f"{record.id}/{job.version_id}"]
    assert report["left_out_damaged_unresolved"] == [rel] and rel not in report["checksums"]
    assert not (Path(report["path"]) / rel).exists()
    assert place.read_bytes() == b"{}"  # the store's own file is untouched


def test_control_an_intact_parse_of_an_unresolved_version_is_carried(svc, tmp_path, monkeypatch):  # noqa: F811
    record, job, _stage, place = _conflict(svc, monkeypatch)
    assert _answer(svc, record) == "not_ready"
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "b", retention=2)
    rel = legacy_manifest_rel(str(record.id), str(job.version_id))
    assert report["ok"] and rel in report["checksums"] and not report.get("left_out_damaged_unresolved")
    assert (Path(report["path"]) / rel).read_bytes() == place.read_bytes()


def test_control_a_backup_that_lists_a_damaged_file_still_fails(svc, tmp_path, monkeypatch):  # noqa: F811
    record, job, _stage, _place = _conflict(svc, monkeypatch)
    assert _answer(svc, record) == "not_ready"
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "b", retention=2)
    rel = legacy_manifest_rel(str(record.id), str(job.version_id))
    (Path(report["path"]) / rel).write_bytes(b"{}")
    checked = backup.verify_document_backup(backup_dir=report["path"])
    assert not checked["ok"] and rel in checked["corrupt"]


def test_postgres_a_damaged_parse_of_an_unresolved_version_is_left_out(pg_store, tmp_path):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    manifest = _recorded(pg_store, sha="")
    row = psycopg.connect("stand-in")._refs["manifests"][0]
    row["unresolved_reason"] = "damaged_invalid"
    manifest.write_bytes(b"{}")
    report = backup._perform_installed_pg_backup(tmp_path / "b", retention=2)
    rel = legacy_manifest_rel(DOC, VER)
    assert report["ok"], report["verification"]
    assert report["left_out_damaged_unresolved"] == [rel] and rel not in report["checksums"]
    assert not (Path(report["path"]) / rel).exists()
    data = json.loads((Path(report["path"]) / "manifest.json").read_text(encoding="utf-8"))
    assert backup_pg.verify_pg_document_backup(report["path"])["ok"] and data["left_out_damaged_unresolved"] == [rel]


def _export(svc, tmp_path, monkeypatch, name: str):
    from kazma_core.migration.bundle import Manifest
    from kazma_core.migration.exporter import _export_document_store

    monkeypatch.setattr("kazma_core.documents.config.get_document_config",
                        lambda **_kwargs: type("Config", (), {"storage_root": svc.storage.root})())
    staging = tmp_path / name
    staging.mkdir()
    _export_document_store(staging, Manifest(), lambda _msg: None)
    return staging / "document-store"


def test_a_migration_export_leaves_out_a_damaged_parse_of_an_unresolved_version(svc, tmp_path, monkeypatch):  # noqa: F811
    record, job = _legacy_in_place(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    place.write_bytes(b"{}")
    assert svc.reprocessing_needed(TENANT, record.id, job.version_id)["reason"].startswith("damaged_")
    bundle = _export(svc, tmp_path, monkeypatch, "bundle")
    assert not (bundle / legacy_manifest_rel(str(record.id), str(job.version_id))).exists()


def test_control_a_damaged_parse_of_a_published_version_still_fails(svc, tmp_path, monkeypatch):  # noqa: F811
    from tests.test_document_parse_published_when_ready import _queued, _run

    record, job = _queued(svc)
    _run(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    place.write_bytes(b"{}")
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "b", retention=2)
    assert not report["ok"] and not report.get("left_out_damaged_unresolved")
    with pytest.raises(RuntimeError, match="do not match their digest"):
        _export(svc, tmp_path, monkeypatch, "bundle")
