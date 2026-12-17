"""Garbage collection keeps a staged parse only while it can still be shown.

Recheck 2 (X9): the collector kept every staged parse of a live version
that had no published manifest, whatever became of its job, so a parse
cancelled after it was written (its raw text) was kept for ever: aged 400
days, a real collection deleted nothing. Now a staged attempt is kept only
while its job can still finish (not ended) or is ready and waits for its
publication; an attempt of a job that ended without becoming ready (cancelled,
failed, rejected) is swept after the grace period like any other leftover.
The collector reads the job queue for that (``DocumentGarbageCollector(jobs=)``);
one that cannot read it keeps every unpublished parse (the safe side).

Negative controls: a ready job's cut-short publication is kept and later
read; a job still running keeps its parse; a fresh cancelled parse waits
for the grace period; a collector with no queue keeps it.
"""

from __future__ import annotations

import os
import time

from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.retention import DocumentGarbageCollector

from tests.test_document_parse_published_when_ready import (  # noqa: F401
    TENANT,
    TEXT,
    _cancel_after,
    _content,
    _queued,
    _run,
    svc,
)

OLD = 400 * 86400


def _staged(svc, record, job):
    return [path for _j, _n, path in svc.storage.for_space(TENANT).staged_manifests(
        document_id=record.id, version_id=job.version_id)]


def _aged(paths, seconds=OLD):
    then = time.time() - seconds
    for path in paths:
        os.utime(path, (then, then))
    return paths


def test_a_cancelled_parse_is_swept_after_the_grace_period(svc):
    record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.PARSING))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.CANCELLED
    path, = _aged(_staged(svc, record, job))
    report = svc.gc.collect()
    assert not report.errors, report.errors
    assert not path.exists() and report.deleted_manifests == 1


def test_control_a_fresh_cancelled_parse_waits_for_the_grace_period(svc):
    record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.PARSING))
    path, = _staged(svc, record, job)
    svc.gc.collect()
    assert path.exists()


def test_control_a_ready_jobs_unpublished_parse_is_kept_and_read(svc, monkeypatch):
    record, job = _queued(svc)
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_publish_manifest", lambda *_a: (_ for _ in ()).throw(OSError("crash")))
        _run(svc)
    path, = _aged(_staged(svc, record, job))
    svc.gc.collect()
    assert path.exists()
    assert TEXT in _content(svc, record)["text"]


def test_control_a_running_jobs_parse_is_kept(svc):
    record, job = _queued(svc)
    claimed = svc.jobs.claim_next(owner="w", lease_seconds=60, tenant_id=TENANT)
    svc.stage_handlers()[DocumentJobState.PARSING](claimed, _Context())
    path, = _aged(_staged(svc, record, job))
    svc.gc.collect()
    assert path.exists()


def test_control_a_collector_that_cannot_read_the_queue_keeps_the_parse(svc):
    record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.PARSING))
    path, = _aged(_staged(svc, record, job))
    DocumentGarbageCollector(repository=svc.repository, storage=svc.storage, config=svc.config).collect()
    assert path.exists()


class _Context:
    def raise_if_cancelled(self) -> None:
        return None

    def note_progress(self) -> None:
        return None
