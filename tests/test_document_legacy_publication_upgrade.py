"""The upgrade records every older build's ready version, and nothing else.

Recheck 4 proved three ways the upgrade of an older build's queue (ready
jobs with no record of their published parse) went wrong:

* Z2 (High): a build that staged its parses and was cut short between the
  ready transition and the publication left the version's only parse
  staged. The upgrade looked only where the version's manifest goes and
  recorded nothing, the first read answered not ready, and garbage
  collection -- which dropped every staged parse of an unrecorded ready
  job -- deleted the only parse once it was old enough.
* Z5 (Medium): the upgrade read the oldest 500 unrecorded jobs, once. A job
  it could not record was read again first at every pass, so one unreadable
  row (or 500) kept every later one from ever being recorded.
* Z3 (Low): the SQLite trigger let an update of the attempt alone through on
  an unrecorded ready row, twice; a record is written once and whole.

Now the upgrade records the job's own staged parse when there is no parse in
place (the newest of its attempts up to the job's, as that build's
verification chose it; only when it is whole and the version's own) and
publishes it; garbage collection keeps an unrecorded ready job's staged
parses until it is recorded or another job of the version is; the upgrade
reads a page at a time by a key recording never changes, passes over what it
cannot record, counts and says it, and the next start tries again; and the
trigger refuses any change to either field once one is set, and a first
record that is not whole.

The older build's state is made with this build's pipeline (a publication cut
short), then its record removed with the triggers off -- what a build before
the record left. The parser is the stand-in of
``tests/test_document_parse_published_when_ready.py``.

Negative controls: a version processed again releases the older job's
parse; a whole first record is taken in both shapes (in place, no attempt;
staged, its attempt). A recorded ready job's older draft is still swept
(``tests/test_document_published_parse_record.py``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import uuid

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.jobs import _ensure_triggers
from kazma_core.documents.models import DocumentJobState, PublishedParse

from tests.test_document_backup_digests import _manifest
from tests.test_document_parse_published_when_ready import (  # noqa: F401
    TENANT,
    TEXT,
    _content,
    _queued,
    _run,
    svc,
)
from tests.test_document_publication_checked import _cut_short


def _space(svc):
    return svc.storage.for_space(TENANT)


def _answer(svc, record) -> str:
    try:
        return _content(svc, record)["text"]
    except DocumentIngestionError as exc:
        return exc.code


def unrecord(svc, job_id) -> None:
    """Remove a ready job's record of its published parse, as a build before
    the record left its ready jobs: with the triggers off, then put back."""
    conn = svc.jobs._conn
    with svc.jobs._lock:
        conn.execute("DROP TRIGGER document_jobs_terminal_no_update")
        conn.execute("DROP TRIGGER document_jobs_published_once")
        conn.execute("UPDATE document_jobs SET published_attempt = NULL, manifest_sha256 = '' WHERE id = ?",
                     (str(job_id),))
        _ensure_triggers(conn)


def _legacy_staged(svc, monkeypatch):
    """A version an older build made ready whose publication a crash cut
    short: its job ready with no record, its only parse staged by the job."""
    record, job, staged = _cut_short(svc, monkeypatch)
    unrecord(svc, job.id)
    ready = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert ready.state is DocumentJobState.READY and ready.publication is None
    assert _space(svc).read_manifest(document_id=record.id, version_id=job.version_id) is None
    return record, ready, staged


def _legacy_in_place(svc, text: str = TEXT):
    """A version an older build made ready with its parse in place."""
    record, job = _queued(svc)
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id,
                               manifest=_manifest(str(record.id), str(job.version_id), text))
    for state in (DocumentJobState.PARSING, DocumentJobState.NORMALIZING, DocumentJobState.INDEXING,
                  DocumentJobState.VERIFYING, DocumentJobState.READY):
        job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    return record, job


def _age(path, days: int = 400) -> None:
    old = time.time() - days * 86400
    os.utime(path, (old, old))


# ── Z2: an older build's only staged parse ─────────────────────────────────


def test_garbage_collection_keeps_an_unrecorded_ready_jobs_only_parse(svc, monkeypatch):
    record, job, staged = _legacy_staged(svc, monkeypatch)
    payload = staged.read_bytes()
    _age(staged)
    report = svc.gc.collect()
    assert not report.errors, report
    assert staged.is_file(), "garbage collection deleted the version's only parse"
    # The upgrade then records it, from exactly those bytes, and publishes it.
    assert svc.record_legacy_publications() == 1
    recorded = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert recorded.publication == PublishedParse(job.attempt, hashlib.sha256(payload).hexdigest())
    final = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    assert final.read_bytes() == payload and not staged.exists()
    assert TEXT in _answer(svc, record)


def test_the_first_read_records_an_older_builds_staged_parse(svc, monkeypatch):
    record, job, staged = _legacy_staged(svc, monkeypatch)
    payload = staged.read_bytes()
    assert TEXT in _answer(svc, record)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).manifest_sha256 == hashlib.sha256(payload).hexdigest()


def test_the_upgrade_takes_the_attempt_the_jobs_verification_read_not_an_older_draft(svc, monkeypatch):
    record, job = _queued(svc)
    _space(svc).write_manifest(
        document_id=record.id, version_id=job.version_id, attempt=(str(job.id), 1),
        manifest=_manifest(str(record.id), str(job.version_id), "Discarded draft 1 March"))
    with svc.jobs._lock, svc.jobs._conn:
        svc.jobs._conn.execute("UPDATE document_jobs SET attempt = 1 WHERE id = ?", (str(job.id),))
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_publish_manifest", lambda *_a: (_ for _ in ()).throw(OSError("crash")))
        _run(svc)
    unrecord(svc, job.id)
    assert svc.record_legacy_publications() == 1
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).published_attempt == 2
    text = _answer(svc, record)
    assert "3 March" in text and "Discarded" not in text


@pytest.mark.parametrize("damage", ["empty", "another_version"])
def test_a_staged_parse_that_is_not_whole_or_not_the_versions_own_is_never_recorded(svc, monkeypatch, damage):
    record, job, staged = _legacy_staged(svc, monkeypatch)
    if damage == "empty":
        staged.write_text("{}", encoding="utf-8")
    else:
        staged.write_text(json.dumps(_manifest(str(record.id), str(uuid.uuid4()), "Deadline: 8 March")), encoding="utf-8")
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication is None


def test_control_a_version_processed_again_releases_the_older_jobs_parse(svc, monkeypatch):
    record, job, staged = _legacy_staged(svc, monkeypatch)
    staged.write_text("{}", encoding="utf-8")  # never recordable
    again = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id,
                             version_id=job.version_id, idempotency_key=f"again-{job.version_id}",
                             actor_id="owner")
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        again = svc.jobs.transition(tenant_id=TENANT, job_id=again.id, expected_state=again.state,
                                    expected_version=again.version, new_state=state)
    _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=again.id).publication is not None
    _age(staged)
    assert not svc.gc.collect().errors
    assert not staged.exists()  # another job of the version is recorded: not needed
    assert TEXT in _answer(svc, record)


# ── Z5: a page at a time, past what cannot be recorded ─────────────────────


def test_one_unrecordable_legacy_row_never_holds_back_the_rest(svc, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="kazma_core.documents.ingestion")
    made = [_legacy_in_place(svc, f"Deadline: {n} April 2027") for n in (1, 2, 3)]
    # The oldest is unreadable: the batch read it first, at every pass.
    first_record, first_job = made[0]
    place = _space(svc).locate_manifest(document_id=first_record.id, version_id=first_job.version_id)
    good = place.read_bytes()
    place.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ingestion, "_LEGACY_RECORD_BATCH", 1)
    assert svc.record_legacy_publications() == 2
    left = svc.jobs.unsettled_ready_jobs().jobs
    assert [job.id for job in left] == [first_job.id]
    assert any("1 version(s) an older build made ready could not be recorded" in r.getMessage()
               for r in caplog.records)
    # Settled as needing reprocessing, why stored in its row (recheck 6, B2):
    # a good copy put back later is never inferred to be the published parse.
    assert svc.jobs.get(tenant_id=TENANT, job_id=first_job.id).unresolved_reason.startswith("damaged_")
    place.write_bytes(good)
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, first_record) == "not_ready"
    for record, _job in made[1:]:
        assert "April 2027" in _answer(svc, record)


def test_the_pages_cover_every_unrecorded_job_once(svc):
    made = [_legacy_in_place(svc) for _ in range(5)]
    ids = sorted(str(job.id) for _record, job in made)
    seen: list[str] = []
    after = None
    while True:
        page = svc.jobs.unsettled_ready_jobs(limit=2, after=after)
        seen += [str(job.id) for job in page.jobs]
        if not page.full:
            break
        after = page.last
    assert seen == ids


# ── Z3: a record is written once, and whole ────────────────────────────────


def _update(svc, sql: str, *params) -> None:
    with svc.jobs._lock:
        svc.jobs._conn.execute(sql, params)


def _record_of(svc, job_id) -> tuple:
    with svc.jobs._lock:
        return tuple(svc.jobs._conn.execute(
            "SELECT published_attempt, manifest_sha256 FROM document_jobs WHERE id = ?", (str(job_id),)).fetchone())


def test_an_attempt_alone_is_never_recorded_on_an_unrecorded_ready_row(svc):
    _record, job = _legacy_in_place(svc)
    for attempt in (7, 9):
        with pytest.raises(sqlite3.DatabaseError, match="recorded once"):
            _update(svc, "UPDATE document_jobs SET published_attempt = ? WHERE id = ?", attempt, str(job.id))
    assert _record_of(svc, job.id) == (None, "")


@pytest.mark.parametrize("record", [(1, "bad"), (1, "A" * 64), (-1, "a" * 64), (1.5, "a" * 64), ("x", "a" * 64)])
def test_a_first_record_that_is_not_whole_is_refused(svc, record):
    _record, job = _legacy_in_place(svc)
    with pytest.raises(sqlite3.DatabaseError, match="recorded once"):
        _update(svc, "UPDATE document_jobs SET published_attempt = ?, manifest_sha256 = ? WHERE id = ?",
                *record, str(job.id))
    assert _record_of(svc, job.id) == (None, "")


@pytest.mark.parametrize(("sql", "value"), [
    ("UPDATE document_jobs SET published_attempt = ? WHERE id = ?", 3),
    ("UPDATE document_jobs SET manifest_sha256 = ? WHERE id = ?", "b" * 64),
])
def test_a_record_once_set_is_never_changed_in_either_field(svc, sql, value):
    _record, job = _legacy_in_place(svc)
    first = PublishedParse(None, "a" * 64)
    assert svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=first)
    with pytest.raises(sqlite3.DatabaseError, match="recorded once"):
        _update(svc, sql, value, str(job.id))
    assert not svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id,
                                           publication=PublishedParse(2, "c" * 64))
    assert _record_of(svc, job.id) == (None, "a" * 64)


def test_a_job_that_ended_unready_never_takes_a_record(svc):
    _record, job = _queued(svc)
    cancelled = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                    expected_version=job.version, new_state=DocumentJobState.CANCELLED)
    with pytest.raises(sqlite3.DatabaseError):
        _update(svc, "UPDATE document_jobs SET published_attempt = 1, manifest_sha256 = ? WHERE id = ?",
                "a" * 64, str(cancelled.id))
    assert _record_of(svc, cancelled.id) == (None, "")


@pytest.mark.parametrize("record", [(None, "a" * 64), (1, "b" * 64), (0, "c" * 64)])
def test_control_a_whole_first_record_is_taken(svc, record):
    """Both shapes: a parse an older build wrote in place (no attempt) and a
    staged attempt."""
    _record, job = _legacy_in_place(svc)
    _update(svc, "UPDATE document_jobs SET published_attempt = ?, manifest_sha256 = ? WHERE id = ?",
            *record, str(job.id))
    assert _record_of(svc, job.id) == record


def _trigger_columns(conn: sqlite3.Connection, name: str) -> set[str]:
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)).fetchone()[0]
    named = re.search(r"BEFORE UPDATE OF (.+?) ON document_jobs", sql, re.S)
    assert named, sql
    return {column.strip() for column in named.group(1).split(",")}


def _unnamed(conn: sqlite3.Connection) -> set[str]:
    """Columns of the job table neither trigger names: a terminal row's
    change to one of them would go through."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(document_jobs)")}
    terminal = _trigger_columns(conn, "document_jobs_terminal_no_update")
    record = _trigger_columns(conn, "document_jobs_published_once")
    assert not terminal & record
    return columns - terminal - record


def test_the_triggers_name_every_column_of_the_job_table(svc, tmp_path):
    with svc.jobs._lock:
        assert _unnamed(svc.jobs._conn) == set()
        assert _trigger_columns(svc.jobs._conn, "document_jobs_published_once") == {
            "published_attempt", "manifest_sha256", "unresolved_reason"}
    # Negative control: a column added to the table and not to the trigger
    # is found (on a copy of the database).
    copy = sqlite3.connect(tmp_path / "copy.db")
    try:
        with svc.jobs._lock:
            svc.jobs._conn.backup(copy)
        copy.execute("ALTER TABLE document_jobs ADD COLUMN added_later TEXT")
        assert _unnamed(copy) == {"added_later"}
    finally:
        copy.close()
