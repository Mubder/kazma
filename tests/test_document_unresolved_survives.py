"""A version that needs reprocessing stays unresolved: through a listing that
fails, a backup, a store opened from that backup, garbage collection, and an
upgrade pass that cannot page.

Recheck 6 proved, on the round-six rules (``ingestion._legacy_evidence``):

* B3 (High): the stage folder of an older build's ready version could not be
  listed (``os.scandir`` refused, direct reads still possible). The listing
  answered "nothing staged", the upgrade recorded the disputed parse in
  place, served it, and garbage collection then removed the aged stage
  that disagreed with it.
* B2 (High): a version that needed reprocessing was so only by files a
  backup never copies (its staged parses). A store opened from a copy of
  the SQLite backup found the disputed parse in place and nothing staged,
  recorded it, and served it.
* Z2 (Medium): garbage collection asked a staged parse's job before its
  version, so the stage of an absent job was deleted from a version that
  was not settled.
* B4 (Medium): the upgrade's cursor made the last key of a page text; a
  page of rows keyed by BLOBs (which SQLite orders after every text) came
  back again and again, and the start waited on it.

The rules now: every lookup the evidence rule makes is complete or it is no
evidence (``storage.StorageUncertain``): the version stays unsettled, keeps
every file, and is tried again. A version found ambiguous is settled ONCE,
why stored in its job's row (``jobs.mark_unresolved``) -- the row a backup
carries -- and a backup's own copy of the queue gives a job it found with no
record and no reason ``unrecorded_at_backup``. Garbage collection asks the
version first. The upgrade binds its cursor with the values the rows hold,
and a page that does not advance ends the pass with a logged diagnostic.

Negative controls: a listing failure is never stored (the version is
recorded once the folder can be read); a settled version's stage of no job
is still swept; rows keyed by text page as before.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core.documents import backup, ingestion
from kazma_core.documents.jobs import JobPage
from kazma_core.documents.models import BlockType, DocumentBlock, DocumentPage, Provenance

from tests._documents_seed import seeded_service
from tests.test_document_backup_digests import _manifest
from tests.test_document_backup_retention_judged import alerts  # noqa: F401
from tests.test_document_legacy_publication_upgrade import _age, _answer, _legacy_staged, _space
from tests.test_document_legacy_upgrade_evidence import _reprocess
from tests.test_document_parse_published_when_ready import TENANT, TEXT, _queued, _run, svc  # noqa: F401


def _conflict(svc, monkeypatch):
    """An older build's ready version, never read since: its job's verified
    attempt staged, and a different whole parse in place."""
    record, job, stage = _legacy_staged(svc, monkeypatch)
    place = stage.parent / f"{job.version_id}.json"
    place.write_text(json.dumps(_manifest(str(record.id), str(job.version_id), "Conflict 8 March")),
                     encoding="utf-8")
    return record, job, stage, place


def _parses_as(service, text: str) -> None:
    """The stand-in parser of ``tests/test_document_parse_published_when_ready.py``, saying *text*."""
    service.service.parse_ingested_blob = lambda _path, **_kw: SimpleNamespace(
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, text),)),),
        provenance=Provenance(source="note.txt", parser="stand-in", parser_version="1"),
        schema_version="1.0", metadata={"language": "en"},
    )


class _PartWay:
    """A listing that yields one entry and then fails."""

    def __init__(self, real) -> None:
        self._real = real
        self._given = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self._real.close()
        return False

    def __iter__(self):
        return self

    def __next__(self):
        if self._given:
            raise OSError(errno.EIO, "the listing failed part way")
        self._given += 1
        return next(self._real)


def _fail_listing(monkeypatch, folder: Path, how: str) -> None:
    """The stage folder cannot be listed (refused, or part way), or its state
    cannot be read; every other path as it is."""
    if how == "state":
        real_stat, real_is_dir = os.stat, Path.is_dir

        def stat(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(errno.EACCES, "the folder's state could not be read")
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(os, "stat", stat)
        # As Path.is_dir answers when the stat is refused.
        monkeypatch.setattr(Path, "is_dir", lambda self, **kw: False if self == folder else real_is_dir(self, **kw))
        return
    real = os.scandir

    def scandir(path=".", *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
            if how == "refused":
                raise PermissionError(errno.EACCES, "directory listing refused")
            return _PartWay(real(path, *args, **kwargs))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", scandir)


# ── B3: a listing that fails is not evidence of absence ─────────────────────


@pytest.mark.parametrize("how", ["refused", "part_way", "state"])
def test_a_stage_folder_that_cannot_be_listed_never_records_the_parse_in_place(svc, monkeypatch, how):
    record, job, stage, place = _conflict(svc, monkeypatch)
    with monkeypatch.context() as patch:
        _fail_listing(patch, stage.parent, how)
        assert svc.record_legacy_publications() == 0
        assert _answer(svc, record) == "not_ready"
        need = svc.reprocessing_needed(TENANT, record.id, job.version_id)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication is None
    assert stage.is_file() and place.is_file()
    # Nothing decided from it: no reason stored, tried again.
    assert need["reason"] == "storage_unreadable"
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).unresolved_reason == ""
    # Listed completely, the two parses disagree: settled as unresolved, once.
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    assert svc.reprocessing_needed(TENANT, record.id, job.version_id)["reason"] == "in_place_differs"
    _age(stage)
    _age(place)
    assert not svc.gc.collect().errors
    assert stage.is_file() and place.is_file()


def test_a_manifest_that_cannot_be_read_is_never_taken_as_absent(svc, monkeypatch):
    record, job, stage, place = _conflict(svc, monkeypatch)
    real = Path.read_bytes

    def refused(self):
        if self == place:
            raise PermissionError(errno.EACCES, "read refused")
        return real(self)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refused)
        assert svc.record_legacy_publications() == 0
        assert svc.reprocessing_needed(TENANT, record.id, job.version_id)["reason"] == "storage_unreadable"
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).unresolved_reason == ""


def test_control_a_failed_listing_is_never_stored_and_the_version_is_recorded_once_listed(svc, monkeypatch):
    """An older build's only parse is staged: while its folder cannot be
    listed the upgrade sees nothing, and that is never settled as "no
    parse"; once listed, the parse is recorded and read."""
    record, job, stage = _legacy_staged(svc, monkeypatch)
    payload = stage.read_bytes()
    with monkeypatch.context() as patch:
        _fail_listing(patch, stage.parent, "refused")
        assert svc.record_legacy_publications() == 0
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).unresolved_reason == ""
    assert svc.record_legacy_publications() == 1
    assert TEXT in _answer(svc, record)
    assert _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id).read_bytes() == payload


# ── B2: needs reprocessing survives a backup and a store opened from it ─────


def test_a_store_opened_from_a_backup_keeps_a_version_that_needs_reprocessing(svc, monkeypatch, tmp_path, alerts):  # noqa: F811
    record, job, stage, place = _conflict(svc, monkeypatch)
    assert _answer(svc, record) == "not_ready"  # found ambiguous: settled so, why in its row
    dest = tmp_path / "backups"
    made = []
    for _ in range(3):
        for earlier in dest.glob("document-store-*"):  # each run a minute after the one before
            then = earlier.stat().st_mtime - 60
            os.utime(earlier, (then, then))
        made.append(backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2))
    copy = shutil.copytree(made[-1]["path"], tmp_path / "restored")
    assert not list(Path(copy).rglob("*.staged.json"))  # the stage that disagreed is not in a backup
    restored = seeded_service(Path(copy))
    try:
        assert _answer(restored, record) == "not_ready"
        need = restored.reprocessing_needed(TENANT, record.id, job.version_id)
        assert need["reason"] == "in_place_differs" and need["source_stored"]
        # A real reprocess, from the original the backup holds, resolves it.
        _parses_as(restored, "Reprocessed 3 March")
        _reprocess(restored, monkeypatch, job.id)
        assert "Reprocessed 3 March" in _answer(restored, record)
    finally:
        restored.close()
    # The backups carry it as unresolved and verify; the window holds.
    assert all(report["ok"] for report in made), [report["verification"] for report in made]
    assert made[-1]["verification"]["unresolved"] == [f"{record.id}/{job.version_id}"]
    assert len(list(dest.iterdir())) == 2


def test_a_backup_taken_before_a_version_was_settled_keeps_it_unresolved_in_its_copy(svc, monkeypatch, tmp_path,
                                                                                       alerts):  # noqa: F811
    record, job, stage, place = _conflict(svc, monkeypatch)  # never read: not settled yet
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "b", retention=2)
    assert report["ok"] is False and "unrecorded_publication" in report["verification"]["invalid_inventory"]
    restored = seeded_service(Path(shutil.copytree(report["path"], tmp_path / "restored")))
    try:
        assert restored.record_legacy_publications() == 0
        assert _answer(restored, record) == "not_ready"
        assert restored.reprocessing_needed(TENANT, record.id, job.version_id)["reason"] == "unrecorded_at_backup"
    finally:
        restored.close()
    # The backup changed only its own copy: the store still decides from its files.
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).unresolved_reason == ""
    assert stage.is_file() and place.is_file()
    assert not list(Path(report["path"]).glob("documents.db-*"))  # no -wal or -shm beside the copy


def test_a_reason_is_written_once_and_never_beside_a_record(svc, monkeypatch):
    record, job, _stage, _place = _conflict(svc, monkeypatch)
    assert svc.jobs.mark_unresolved(tenant_id=TENANT, job_id=job.id, reason="in_place_differs")
    assert not svc.jobs.mark_unresolved(tenant_id=TENANT, job_id=job.id, reason="no_parse")
    from kazma_core.documents.models import PublishedParse

    assert not svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=PublishedParse(None, "a" * 64))
    conn = svc.jobs._conn
    with svc.jobs._lock:
        for sql, params in [("UPDATE document_jobs SET unresolved_reason = '' WHERE id = ?", (str(job.id),)),
                            ("UPDATE document_jobs SET manifest_sha256 = ? WHERE id = ?", ("a" * 64, str(job.id)))]:
            with pytest.raises(sqlite3.DatabaseError, match="recorded once"):
                conn.execute(sql, params)
    _ready, queued = _queued(svc)
    # Control: a whole record of a ready job's parse is still taken once.
    _run(svc)
    done = svc.jobs.get(tenant_id=TENANT, job_id=queued.id)
    assert done.publication is not None and done.unresolved_reason == ""
    assert not svc.jobs.mark_unresolved(tenant_id=TENANT, job_id=done.id, reason="no_parse")


# ── Z2: garbage collection asks the version first ───────────────────────────


@pytest.mark.parametrize("settled", [False, True])
def test_garbage_collection_keeps_every_stage_of_a_version_not_settled(svc, monkeypatch, settled):
    record, job, stage, place = _conflict(svc, monkeypatch)
    if settled:
        assert _answer(svc, record) == "not_ready"
    other = stage.with_name(stage.name.replace(str(job.id), str(uuid.uuid4())))
    shutil.copyfile(stage, other)
    for path in (stage, other, place):
        _age(path)
    assert not svc.gc.collect().errors
    assert stage.is_file() and other.is_file() and place.is_file()


def test_control_a_settled_versions_stage_of_no_job_is_swept(svc):
    record, job = _queued(svc)
    _run(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    stray = place.with_name(f"{job.version_id}.{uuid.uuid4()}.1.staged.json")
    stray.write_bytes(place.read_bytes())
    _age(stray)
    assert not svc.gc.collect().errors
    assert not stray.exists() and place.is_file()


# ── B4: the upgrade's cursor advances, or the pass ends and says so ─────────


def _blob_keyed_ready_rows(svc, record, job, count: int) -> None:
    """*count* ready jobs keyed by BLOB ids (an import's noncanonical keys),
    each its own document's first version; constraints and triggers intact."""
    with svc.jobs._lock, svc.jobs._conn as conn:
        conn.execute("BEGIN IMMEDIATE")
        columns = [row[1] for row in conn.execute("PRAGMA table_info(documents)")]
        fields = ", ".join("?" if name == "id" else "NULL" if name == "current_version_id" else name
                           for name in columns)
        for n in range(count):
            doc, ver = str(uuid.uuid4()), str(uuid.uuid4())
            conn.execute(f"INSERT INTO documents SELECT {fields} FROM documents WHERE id = ?",  # noqa: S608
                         (doc, str(record.id)))
            conn.execute(
                """INSERT INTO document_versions(id, tenant_id, document_id, version_number, source_blob_id,
                       source_sha256, original_filename, mime_type, metadata_json, created_at)
                   SELECT ?, tenant_id, ?, 1, source_blob_id, source_sha256, original_filename, mime_type,
                          metadata_json, created_at FROM document_versions WHERE id = ?""",
                (ver, doc, str(job.version_id)))
            conn.execute(
                """INSERT INTO document_jobs(id, tenant_id, workspace_id, document_id, version_id, state, stage,
                       idempotency_key, max_attempts, created_at, updated_at)
                   VALUES (?, ?, 'w', ?, ?, 'ready', 'ready', ?, 3, '2025-01-01', '2025-01-01')""",
                (uuid.uuid4().bytes, TENANT, doc, ver, f"blob-{n}"))
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


class _NeverEnded(Exception):
    pass


def _bounded(svc, monkeypatch, *, most: int) -> list:
    """Each page's last key, as the pass reads them; a pass past *most* pages
    is stopped here (it did not advance)."""
    seen: list = []
    real = svc.jobs.unsettled_ready_jobs

    def page(**kwargs):
        if len(seen) >= most:
            raise _NeverEnded(seen)
        found = real(**kwargs)
        seen.append(found.last)
        return found

    monkeypatch.setattr(svc.jobs, "unsettled_ready_jobs", page)
    return seen


def test_the_upgrade_pages_past_rows_keyed_by_blobs(svc, monkeypatch):
    monkeypatch.setattr(ingestion, "_LEGACY_RECORD_BATCH", 10)
    record, job = _queued(svc)
    _blob_keyed_ready_rows(svc, record, job, 25)
    seen = _bounded(svc, monkeypatch, most=10)
    assert svc.record_legacy_publications() == 0
    # 10, 10, then 5: each page after the one before, each key as stored.
    assert len(seen) == 3 and len(set(seen[:2])) == 2 and all(isinstance(last[0], bytes) for last in seen)


def test_control_rows_keyed_by_text_page_as_before(svc, monkeypatch):
    from tests.test_document_legacy_publication_upgrade import _legacy_in_place

    monkeypatch.setattr(ingestion, "_LEGACY_RECORD_BATCH", 2)
    made = [_legacy_in_place(svc, f"Deadline: {n} May 2027") for n in range(5)]
    seen = _bounded(svc, monkeypatch, most=10)
    assert svc.record_legacy_publications() == 5
    assert all(isinstance(last[0], str) for last in seen if last is not None)
    for record_, _job in made:
        assert "May 2027" in _answer(svc, record_)


def test_a_page_that_does_not_advance_ends_the_pass_and_says_so(svc, monkeypatch, caplog):
    caplog.set_level(logging.ERROR, logger="kazma_core.documents.ingestion")
    calls: list = []

    def same(**kwargs):
        calls.append(kwargs.get("after"))
        if len(calls) > 10:
            raise _NeverEnded(calls)
        return JobPage([], ("the same key", TENANT), True, 0)

    monkeypatch.setattr(svc.jobs, "unsettled_ready_jobs", same)
    assert svc.record_legacy_publications() == 0
    assert calls == [None, ("the same key", TENANT)]
    assert any(record.levelno == logging.ERROR and "did not advance" in record.getMessage()
               for record in caplog.records)
