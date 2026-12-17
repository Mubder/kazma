"""A restore takes an unproven backup only when it is genuinely an older
build's, and checks what it restored before it reports success.

Recheck 5, A6 (High): a fresh, verified backup lost its ready manifest with
its two entries, then its ``ready_versions`` and ``queue_inventory_sha256``,
keeping ``jobs_backend`` and ``ready_count``. Verification reported it was
not an older build's (``older_format`` False) and default restore refused
it -- but ``--accept-unproven-inventory`` restored it, and reported success
with a ready job whose file was not there.

Now the opt-in takes only a backup with NONE of the inventory fields (an
older build's), or one whose inventory is whole and bound and only names a
ready version with no whole record; a current backup with any field missing
or inconsistent is always refused. And after any restore the restored ready
versions are checked against the files put back: a mismatch fails the
restore instead of reporting success.

The real ``pg_dump`` case is in ``tests/test_document_pg_backup_restore.py``;
here Postgres is the stand-in connection of
``tests/test_document_backup_digests.py``.

Negative controls: an older build's intact backup is restored when asked;
an unedited backup restores and its check passes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from kazma_core.documents import backup_pg
from kazma_core.documents.storage import legacy_manifest_rel

from tests.test_document_backup_counts_only_proven import _INVENTORY, _pg_backup, _recorded
from tests.test_document_backup_digests import DOC, TENANT, VER, pg_store  # noqa: F401

_TARGET = "postgresql://stand-in/db"


def _restore(folder: Path, root: Path, **kwargs) -> dict:
    return backup_pg.restore_pg_document_backup(folder, target_dsn=_TARGET, storage_root=root,
                                                restore=lambda *a, **k: 0, **kwargs)


def _write(folder: Path, data: dict) -> None:
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")


def test_a_current_backup_with_part_of_its_inventory_lost_is_never_restored(pg_store, tmp_path):
    folder, data = _pg_backup(pg_store, tmp_path)
    rel = legacy_manifest_rel(DOC, VER)
    (folder / rel).unlink()
    data["required"].remove(rel)
    del data["checksums"][rel]
    _write(folder, data)
    assert backup_pg.verify_pg_document_backup(folder)["missing"]
    del data["ready_versions"], data["queue_inventory_sha256"]
    _write(folder, data)
    checked = backup_pg.verify_pg_document_backup(folder)
    assert checked["ok"] is False and checked["older_format"] is False
    for asked in (False, True):
        with pytest.raises(RuntimeError, match="failed verification"):
            _restore(folder, tmp_path / f"restored-{asked}", accept_unproven_inventory=asked)
        assert not (tmp_path / f"restored-{asked}").exists()
    assert checked["usable"]  # every file it holds is intact: only its inventory is incomplete


@pytest.mark.parametrize("field", _INVENTORY[:4])
def test_any_one_inventory_field_lost_is_refused_even_when_asked(pg_store, tmp_path, field):
    folder, data = _pg_backup(pg_store, tmp_path)
    data.pop(field)
    _write(folder, data)
    with pytest.raises(RuntimeError, match="failed verification"):
        _restore(folder, tmp_path / "restored", accept_unproven_inventory=True)


def test_control_an_older_builds_intact_backup_is_restored_when_asked(pg_store, tmp_path):
    folder, data = _pg_backup(pg_store, tmp_path)
    for field in _INVENTORY:
        data.pop(field, None)
    _write(folder, data)
    assert backup_pg.verify_pg_document_backup(folder)["older_format"]
    with pytest.raises(RuntimeError, match="failed verification"):
        _restore(folder, tmp_path / "refused")
    restored = _restore(folder, tmp_path / "restored", accept_unproven_inventory=True)
    assert restored["ok"] and (tmp_path / "restored" / legacy_manifest_rel(DOC, VER)).is_file()


def test_a_bound_inventory_with_an_unrecorded_version_is_restored_only_when_asked(pg_store, tmp_path):
    """A store holding a version that needs reprocessing never makes a backup
    that verifies; its backups must still be restorable, when asked."""
    root, _original = pg_store
    _recorded(pg_store, sha="")  # the authoritative ready job has no record
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path / "b",
                                                  dump=lambda _d, path, **_k: (path.write_bytes(b"PGDMP x"), path)[1])
    checked = backup_pg.verify_pg_document_backup(report["path"])
    assert checked["problems"] == ["unrecorded_publication"] and checked["usable"]
    with pytest.raises(RuntimeError, match="failed verification"):
        _restore(Path(report["path"]), tmp_path / "refused")
    assert _restore(Path(report["path"]), tmp_path / "restored", accept_unproven_inventory=True)["ok"]


def test_a_restored_ready_version_without_its_file_fails_the_restore(pg_store, tmp_path):
    import psycopg

    folder, _data = _pg_backup(pg_store, tmp_path)
    # The dump holds a ready version the backup's inventory never named.
    psycopg.connect("stand-in")._refs["manifests"].append(
        {"tenant": TENANT, "doc": "33333333-3333-4333-8333-333333333333",
         "ver": "44444444-4444-4444-8444-444444444444", "sha": "e" * 64})
    with pytest.raises(RuntimeError, match="do not match the files"):
        _restore(folder, tmp_path / "restored")


def test_control_an_unedited_backup_restores_and_its_check_passes(pg_store, tmp_path):
    folder, _data = _pg_backup(pg_store, tmp_path)
    restored = _restore(folder, tmp_path / "restored")
    assert restored["ok"]
    assert backup_pg._restored_ready_mismatch(_TARGET, tmp_path / "restored") == []
