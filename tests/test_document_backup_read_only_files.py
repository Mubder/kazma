"""A read-only file in the store never blocks a backup or leaves a partial one.

Recheck 8 proved (R8-4, Low; B2 PARTLY): a damaged parse of a version that
needs reprocessing is left out of a backup and a migration bundle (B2). The
copy was made with ``shutil.copystat``, which carries the original's
permission bits: a read-only original made a read-only copy, and on Windows
the copy could not then be removed -- the backup failed with WinError 5, its
``.partial`` folder was abandoned outside retention (one per run), and the
migration export failed the same way. A writable file of the same bytes was
left out and the backup verified.

The rule now: ``backup.copy_object`` gives a copy the original's times and
never its permission bits -- the copy is the backup's own, writable by it,
and the original is never changed. A failed run's partial folder that cannot
be removed is said (``backup.discard_partial``).

On a POSIX file system a read-only file in a writable folder can be removed,
so the failure itself shows on Windows only; that every copy is writable is
checked on both.

Negative controls: a writable damaged file is left out the same way; the live
read-only file keeps its bytes and its mode.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from kazma_core.documents import backup as b

from tests.test_document_backup_counts_only_proven import _recorded
from tests.test_document_backup_digests import pg_store  # noqa: F401
from tests.test_document_backup_keeps_last_parse import _export
from tests.test_document_legacy_publication_upgrade import _answer, _legacy_in_place, _space
from tests.test_document_parse_published_when_ready import svc  # noqa: F401


def _writable(path: Path) -> bool:
    return bool(path.stat().st_mode & stat.S_IWUSR)


@pytest.fixture
def read_only():
    """Paths made read-only for a test, made writable again after it."""
    made: list[Path] = []

    def mark(path: Path) -> Path:
        path.chmod(stat.S_IREAD)
        made.append(path)
        return path

    yield mark
    for path in made:
        if path.exists():
            path.chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.parametrize("mode", ["read_only", "control_writable"])
def test_sqlite_a_read_only_damaged_parse_is_left_out_of_a_backup_and_an_export(svc, tmp_path, monkeypatch, read_only, mode):  # noqa: F811
    doc, job = _legacy_in_place(svc)
    place = _space(svc).locate_manifest(document_id=doc.id, version_id=job.version_id)
    place.write_bytes(b"{}")
    assert _answer(svc, doc) == "not_ready"
    blob = next(path for path in (svc.storage.root).rglob("*") if path.is_file() and "originals" in path.parts)
    if mode == "read_only":
        read_only(place)
        read_only(blob)
    dest = tmp_path / "history"
    report = b.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert report["ok"], report.get("error") or report.get("verification")
    rel = place.relative_to(svc.storage.root).as_posix()
    assert report["left_out_damaged_unresolved"] == [rel]
    assert not list(dest.glob(".*.partial"))
    folder = Path(report["path"])
    assert not (folder / rel).exists()
    # Every copy is the backup's own and writable; the original is unchanged.
    assert all(_writable(path) for path in folder.rglob("*") if path.is_file())
    assert place.read_bytes() == b"{}" and _writable(place) is (mode != "read_only")
    bundle = _export(svc, tmp_path, monkeypatch, "bundle")
    assert not (bundle / rel).exists()
    assert all(_writable(path) for path in bundle.rglob("*") if path.is_file())


@pytest.mark.parametrize("mode", ["read_only", "control_writable"])
def test_postgres_a_read_only_damaged_parse_is_left_out_of_a_backup_and_an_export(pg_store, tmp_path, read_only, mode):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.migration.bundle import Manifest
    from kazma_core.migration.exporter import _export_postgres_document_content

    place = _recorded(pg_store, sha="")
    psycopg.connect("stand-in")._refs["manifests"][0]["unresolved_reason"] = "damaged_manifest_unreadable"
    place.write_bytes(b"{}")
    if mode == "read_only":
        read_only(place)
        read_only(pg_store[1])  # the original, carried
    dest = tmp_path / "backup"
    for _run in range(2):
        report = b._perform_installed_pg_backup(dest, retention=1)
        assert report["ok"], report.get("error") or report.get("verification")
    assert not list(dest.glob(".*.partial"))
    assert all(_writable(path) for path in dest.rglob("*") if path.is_file())
    staging = tmp_path / "export"
    _export_postgres_document_content("stand-in", pg_store[0], staging, Manifest(), lambda _msg: None)
    assert not (staging / "document-store" / place.relative_to(pg_store[0])).exists()
    assert all(_writable(path) for path in staging.rglob("*") if path.is_file())
    assert place.read_bytes() == b"{}"


def test_a_partial_folder_that_cannot_be_removed_is_said(tmp_path, monkeypatch, caplog):
    partial = tmp_path / ".document-store-1-x.partial"
    partial.mkdir()

    def refused(*_a, **_k):
        raise PermissionError(13, "refused, as Windows refused it")

    monkeypatch.setattr(os, "rmdir", refused)  # the folder's own removal (its run's mark goes last)
    with caplog.at_level("WARNING", logger="kazma_core.documents.backup"):
        b.discard_partial(partial, "documents.backup")
    assert "could not be removed" in caplog.text and partial.name in caplog.text
    monkeypatch.undo()
    caplog.clear()
    with caplog.at_level("WARNING", logger="kazma_core.documents.backup"):
        b.discard_partial(partial, "documents.backup")
    # Negative control: removed, nothing said.
    assert not partial.exists() and "could not be removed" not in caplog.text


def test_the_copy_keeps_the_originals_times(tmp_path):
    src = tmp_path / "src.bin"
    src.write_bytes(b"x")
    os.utime(src, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    digest, intact = b.copy_object(src, tmp_path / "out" / "src.bin", "src.bin")
    assert intact and (tmp_path / "out" / "src.bin").stat().st_mtime_ns == src.stat().st_mtime_ns
