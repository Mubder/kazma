"""Which parse of a version is the published one: recorded when it is ready.

Recheck 3 traced X6, D4, Y2, Y4 and the two limits the previous round stated
to one cause: nothing durable said which parse is THE published one, so every
reader re-derived it from what was on disk and from the whole job history.

* X6 / the first limit: a publication cut short was finished by the first
  reader from whatever staged file it found that was consistent with itself,
  so a different whole parse of the same version put there after the
  verification was shown -- even while the worker's own publication was
  only delayed.
* Y2: a staged parse that failed its check was set aside, and the next read
  picked the next older attempt's draft, a parse nobody verified.
* D4 / the second limit: a parse an older build wrote in place was read
  while its job was still running, and again once a Retry of its failed job
  was merely queued.
* Y4: a read of a published document listed every job of the document and
  read each one, and an unavailable queue escaped as a driver error.

The ready transition now records, in the same transaction, the attempt and
the SHA-256 of the exact manifest bytes it verified
(``document_jobs.published_attempt`` / ``manifest_sha256``). A manifest is
readable only when its bytes hash to that record; the first reader of a
publication cut short publishes only the recorded attempt, and only when
its bytes match; a version an older build made ready is recorded once from
its in-place parse (the upgrade), and any other in-place parse is never read.

The parser is the stand-in of ``tests/test_document_parse_published_when_ready.py``.

Negative controls: the recorded parse cut short is shown at the first read;
the recorded attempt, not an older draft, is what is shown; a legacy ready
version is recorded and read; a job that did not become ready records nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest
from kazma_core.documents import worker as worker_module
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.worker import DocumentWorker

from tests._as_request import in_space
from tests._documents_seed import seed_unready_document
from tests.test_document_backup_digests import _manifest
from tests.test_document_parse_published_when_ready import (  # noqa: F401
    TENANT,
    TEXT,
    _cancel_after,
    _content,
    _queued,
    _run,
    svc,
)
from tests.test_document_publication_checked import _cut_short, _in_place
from tests.test_document_retry_once import _dead


def _space(svc):
    return svc.storage.for_space(TENANT)


def _answer(svc, record) -> str:
    """The document's text, or the code of the refusal."""
    try:
        return _content(svc, record)["text"]
    except DocumentIngestionError as exc:
        return exc.code


def _published_bytes(svc, record, job) -> bytes | None:
    path = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    return path.read_bytes() if path.is_file() else None


def _crash(*_args, **_kwargs):
    raise OSError("crash")


# ── the record ──────────────────────────────────────────────────────────────


def test_the_ready_transition_records_the_exact_bytes_it_published(svc):
    record, job = _queued(svc)
    _run(svc)
    ready = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert ready.state is DocumentJobState.READY
    assert ready.manifest_sha256 == hashlib.sha256(_published_bytes(svc, record, job)).hexdigest()
    assert ready.published_attempt == ready.attempt == 1


def test_control_a_job_that_ended_unready_records_nothing(svc):
    _record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.VERIFYING))
    cancelled = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert cancelled.state is DocumentJobState.CANCELLED
    assert cancelled.manifest_sha256 == "" and cancelled.published_attempt is None


# ── X6 and the first limit: only what was verified ──────────────────────────


def test_a_whole_replacement_of_a_cut_short_parse_is_never_shown(svc, monkeypatch):
    record, job, staged = _cut_short(svc, monkeypatch)
    staged.write_text(json.dumps(_manifest(str(record.id), str(job.version_id), "Deadline: 8 March")),
                      encoding="utf-8")
    assert _answer(svc, record) == "not_ready"
    assert _answer(svc, record) == "not_ready"
    assert _published_bytes(svc, record, job) is None


def test_a_manifest_put_beside_a_cut_short_publication_is_replaced_by_the_recorded_one(svc, monkeypatch):
    """A whole parse at the version's own name is not the recorded one: the
    first read publishes the recorded attempt over it."""
    record, job, _staged = _cut_short(svc, monkeypatch)
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id,
                               manifest=_manifest(str(record.id), str(job.version_id), "Deadline: 8 March"))
    text = _answer(svc, record)
    assert "3 March" in text and "8 March" not in text


def test_a_live_reader_never_shows_a_replacement_while_the_publisher_is_delayed(svc, monkeypatch):
    monkeypatch.setattr(worker_module, "_STALL_GRACE_S", 0.1)
    record, job = _queued(svc)
    real = svc._publish_manifest
    calls = []
    entered, release, ended = threading.Event(), threading.Event(), threading.Event()

    def delayed(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            return real(*args, **kwargs)
        entered.set()
        release.wait(10)
        try:
            return real(*args, **kwargs)
        finally:
            ended.set()

    monkeypatch.setattr(svc, "_publish_manifest", delayed)
    worker = DocumentWorker(svc.jobs, svc.stage_handlers())
    claimed = svc.jobs.claim_next(owner="w", tenant_id=TENANT, lease_seconds=60)

    async def scenario() -> str:
        task = asyncio.ensure_future(worker._process_claimed(claimed, "w"))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            await asyncio.wait_for(asyncio.shield(task), 3)  # the worker moved on (X8)
            (_j, _n, staged), = _space(svc).staged_manifests(document_id=record.id, version_id=job.version_id)
            staged.write_text(json.dumps(_manifest(str(record.id), str(job.version_id), "Deadline: 8 March")),
                              encoding="utf-8")
            return await asyncio.to_thread(_answer, svc, record)
        finally:
            release.set()
            await asyncio.to_thread(ended.wait, 5)
            await task

    read = asyncio.run(scenario())
    assert "8 March" not in read
    assert "8 March" not in _answer(svc, record)


# ── Y2: quarantine never makes an older draft readable ──────────────────────


def _older_draft_then_ready(svc, monkeypatch):
    """Attempt 1 left a draft (a writer that lost its lease); attempt 2 ran
    to ready and its publication was cut short."""
    record, job = _queued(svc)
    _space(svc).write_manifest(
        document_id=record.id, version_id=job.version_id, attempt=(str(job.id), 1),
        manifest=_manifest(str(record.id), str(job.version_id), "Discarded draft 1 March"))
    with svc.jobs._lock, svc.jobs._conn:
        svc.jobs._conn.execute("UPDATE document_jobs SET attempt = 1 WHERE id = ?", (str(job.id),))
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_publish_manifest", _crash)
        _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    attempts = {n: path for _j, n, path in _space(svc).staged_manifests(document_id=record.id,
                                                                         version_id=job.version_id)}
    assert sorted(attempts) == [1, 2] and "3 March" in attempts[2].read_text(encoding="utf-8")
    return record, job, attempts


def test_a_damaged_recorded_attempt_never_falls_back_to_an_older_draft(svc, monkeypatch):
    record, job, attempts = _older_draft_then_ready(svc, monkeypatch)
    attempts[2].write_text("{}", encoding="utf-8")
    first, second = _answer(svc, record), _answer(svc, record)
    assert first == second == "not_ready"
    assert _published_bytes(svc, record, job) is None


def test_control_the_recorded_attempt_not_an_older_draft_is_shown(svc, monkeypatch):
    record, _job, _attempts = _older_draft_then_ready(svc, monkeypatch)
    text = _answer(svc, record)
    assert "3 March" in text and "Discarded" not in text


def test_garbage_collection_keeps_only_the_recorded_staged_attempt(svc, monkeypatch):
    record, job, attempts = _older_draft_then_ready(svc, monkeypatch)
    old = time.time() - 400 * 86400
    for path in attempts.values():
        os.utime(path, (old, old))
    report = svc.gc.collect()
    assert not report.errors, report
    left = {n for _j, n, _p in _space(svc).staged_manifests(document_id=record.id, version_id=job.version_id)}
    assert left == {2}  # the draft is gone; the recorded attempt waits for its publication
    assert "3 March" in _answer(svc, record)


# ── D4 and the second limit: a parse an older build wrote in place ──────────


def test_a_legacy_in_place_parse_is_not_read_while_its_job_runs(svc):
    record, job = _queued(svc)
    during = []

    def read_then_cancel(current):
        during.append(_answer(svc, record))
        svc.cancel_job(tenant_id=TENANT, job_id=current.id, actor_id="owner")

    _run(svc, _in_place(svc, record, job, then=read_then_cancel))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.CANCELLED
    assert during == ["not_ready"]
    assert _answer(svc, record) == "not_ready"


def test_control_a_legacy_in_place_parse_is_read_once_its_job_is_ready(svc):
    record, job = _queued(svc)
    during = []
    _run(svc, _in_place(svc, record, job, then=lambda _current: during.append(_answer(svc, record))))
    assert during == ["not_ready"]
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    assert TEXT in _answer(svc, record)


def test_a_failed_legacy_parse_stays_unread_through_its_retry(svc, monkeypatch):
    monkeypatch.setattr(svc.service, "inspect_path",
                        lambda _path: SimpleNamespace(mime_type="text/plain", extension=".txt"))
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="first run")
    dead = _dead(svc, seeded.job_id)
    record = svc.repository.get_document(tenant_id=TENANT, document_id=dead.document_id)
    before = _answer(svc, record)
    with in_space(TENANT, "owner"):
        successor = svc.retry_job(tenant_id=TENANT, actor_id="owner", job_id=dead.id)["job_id"]
    assert svc.jobs.get(tenant_id=TENANT, job_id=successor).state is DocumentJobState.READY_TO_PARSE
    assert before == _answer(svc, record) == "not_ready"


def _legacy_ready(svc, text: str = TEXT):
    """A version an older build made ready: its parse in place, its job
    ready, and no record of a published parse."""
    record, job = _queued(svc)
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id,
                               manifest=_manifest(str(record.id), str(job.version_id), text))
    for state in (DocumentJobState.PARSING, DocumentJobState.NORMALIZING, DocumentJobState.INDEXING,
                  DocumentJobState.VERIFYING, DocumentJobState.READY):
        job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    return record, job


def test_control_a_legacy_ready_version_is_recorded_once_and_read(svc):
    record, job = _legacy_ready(svc)
    in_place = _published_bytes(svc, record, job)
    assert TEXT in _answer(svc, record)
    recorded = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert recorded.manifest_sha256 == hashlib.sha256(in_place).hexdigest()
    assert recorded.published_attempt is None  # in place, not a staged attempt
    # From here the record is the proof: a whole replacement is not it.
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id,
                               manifest=_manifest(str(record.id), str(job.version_id), "Deadline: 8 March"))
    assert _answer(svc, record) == "not_ready"


def test_a_legacy_ready_version_whose_parse_is_damaged_is_never_recorded(svc):
    record, job = _legacy_ready(svc)
    _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id).write_text("{}", encoding="utf-8")
    assert _answer(svc, record) == "not_ready"
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).manifest_sha256 == ""


def test_the_upgrade_records_every_legacy_ready_version_and_no_other(svc, monkeypatch):
    first, first_job = _legacy_ready(svc)
    second, second_job = _legacy_ready(svc, "Deadline: 4 April 2027")
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="still processing")
    assert svc.record_legacy_publications() == 2
    for job in (first_job, second_job):
        assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).manifest_sha256
    assert svc.jobs.get(tenant_id=TENANT, job_id=seeded.job_id).manifest_sha256 == ""
    assert svc.record_legacy_publications() == 0  # once
    # The reads ask only the record now.
    monkeypatch.setattr(svc.jobs, "document_job_ids", _crash)
    assert TEXT in _answer(svc, first) and "4 April" in _answer(svc, second)


# ── Y4: the record is the proof, not the job history ───────────────────────


def test_a_published_read_asks_the_record_not_the_job_history(svc, monkeypatch):
    record, job = _queued(svc)
    _run(svc)
    for n in range(7):
        svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id,
                         version_id=job.version_id, idempotency_key=f"old-{n}", actor_id="owner")
    looked: list[object] = []
    real_get = svc.jobs.get

    def counted(**kwargs):
        looked.append(kwargs["job_id"])
        return real_get(**kwargs)

    monkeypatch.setattr(svc.jobs, "get", counted)
    monkeypatch.setattr(svc.jobs, "document_job_ids", _crash)
    assert TEXT in _answer(svc, record)
    assert looked == []


def test_an_unreadable_queue_is_said_as_unavailable(svc, monkeypatch):
    record, _job = _queued(svc)
    _run(svc)

    def down(**_kwargs):
        raise sqlite3.OperationalError("simulated unavailable queue")

    monkeypatch.setattr(svc.jobs, "ready_parse", down, raising=False)
    monkeypatch.setattr(svc.jobs, "document_job_ids", down)
    with pytest.raises(DocumentIngestionError) as refused:
        _content(svc, record)
    assert refused.value.code == "repository_unavailable"


# ── the record is written once; the rest of a ready row never ──────────────


def test_a_ready_row_is_immutable_but_for_its_record_written_once(svc):
    from kazma_core.documents.jobs import _JOB_COLUMNS, SETTLEMENT_COLUMNS

    with svc.jobs._lock:
        columns = {row[1] for row in svc.jobs._conn.execute("PRAGMA table_info(document_jobs)")}
    # The terminal trigger names every column but the settlement's (the record, or why it is unresolved).
    assert columns == set(_JOB_COLUMNS) | set(SETTLEMENT_COLUMNS)
    _record, job = _queued(svc)
    _run(svc)
    conn = svc.jobs._conn
    with svc.jobs._lock:
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            conn.execute("UPDATE document_jobs SET error_code = 'changed' WHERE id = ?", (str(job.id),))
        with pytest.raises(sqlite3.DatabaseError, match="recorded once"):
            conn.execute("UPDATE document_jobs SET manifest_sha256 = ? WHERE id = ?", ("0" * 64, str(job.id)))


def test_an_older_builds_trigger_is_replaced_so_the_upgrade_can_record(tmp_path):
    from kazma_core.documents.jobs import DocumentJobRepository
    from kazma_core.documents.models import PublishedParse
    from kazma_core.documents.repository import DocumentRepository

    from tests._documents_seed import seeded_service

    svc = seeded_service(tmp_path / "store")
    try:
        record, job = _queued(svc)
        for state in (DocumentJobState.PARSING, DocumentJobState.NORMALIZING, DocumentJobState.INDEXING,
                      DocumentJobState.VERIFYING, DocumentJobState.READY):
            job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                      expected_version=job.version, new_state=state)
        conn = svc.jobs._conn
        with svc.jobs._lock:  # the trigger an older build made: every update of a ready row refused
            conn.execute("DROP TRIGGER document_jobs_terminal_no_update")
            conn.execute("DROP TRIGGER document_jobs_published_once")
            conn.execute("""CREATE TRIGGER document_jobs_terminal_no_update BEFORE UPDATE ON document_jobs
                WHEN OLD.state IN ('rejected', 'ready', 'cancelled', 'dead_letter')
                BEGIN SELECT RAISE(ABORT, 'terminal document jobs are immutable'); END""")
        record_it = PublishedParse(None, "a" * 64)
        # Negative control: under the older trigger the upgrade cannot record.
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=record_it)
        assert isinstance(svc.repository, DocumentRepository)
        DocumentJobRepository(svc.repository)  # a start of this build
        assert svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=record_it)
        assert not svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=record_it)
    finally:
        svc.close()
