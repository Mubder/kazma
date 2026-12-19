"""A ready parse is published once, as it was verified, by one rule.

Recheck 2 found four ways round "a parse is readable once its job is ready":

* X6: a publication cut short after the ready transition was made at the
  first read from whatever the staged file held then: bytes changed after
  verification ("3 March" -> "8 March", digest left as it was) were shown.
  Publication (``SpaceStorage.publish_staged_manifest``) now checks the bytes
  it moves by the manifest rule (``models.checked_manifest``: whole, its IR
  matching its digest, its own document and version), and the worker's own
  publication also against the digest of the bytes it verified; it publishes
  exactly the bytes it checked, and a parse that fails is set aside, never
  shown.
* X7: two readers repairing the same cut-short publication both chose the
  staged file before either moved it; one moved it and the other failed with
  FileNotFoundError. The move is idempotent now: a reader that finds the
  staged file gone reads the published one.
* X8: the worker waited for the publication after the ready transition with
  no bound, so a hung disk tied up its slot with the job already ready. The
  worker waits ``_STALL_GRACE_S`` at most, then leaves it (the next reader
  publishes it, by the same rule).
* D4 (residual): a parse an earlier build wrote in place (the version's
  manifest name) before its job was cancelled stayed readable and indexable.
  A version's manifest is never read while every job of the version ended
  without becoming ready.

The parser is the stand-in of ``tests/test_document_parse_published_when_ready.py``.

Negative controls: an unchanged cut-short publication is made at the first
read; a quick publication is waited for; an in-place parse of a job that
became ready is read.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from kazma_core.documents import worker as worker_module
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.storage import SpaceStorage
from kazma_core.documents.worker import DocumentWorker

from tests.test_document_backup_digests import _manifest
from tests.test_document_parse_published_when_ready import TENANT, TEXT, _content, _queued, _run, svc  # noqa: F401


def _space(svc):
    return svc.storage.for_space(TENANT)


def _cut_short(svc, monkeypatch):
    """A run to ready whose publication a crash cut short; its staged parse."""
    record, job = _queued(svc)
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_publish_manifest", lambda *_a: (_ for _ in ()).throw(OSError("crash")))
        _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    (_job, _n, staged), = _space(svc).staged_manifests(document_id=record.id, version_id=job.version_id)
    return record, job, staged


def _published(svc, record, job):
    return _space(svc).read_manifest(document_id=record.id, version_id=job.version_id)


# ── X6 ──────────────────────────────────────────────────────────────────────


def test_a_parse_changed_after_verification_is_never_published(svc, monkeypatch):
    record, job, staged = _cut_short(svc, monkeypatch)
    staged.write_text(staged.read_text(encoding="utf-8").replace("3 March", "8 March"), encoding="utf-8")
    with pytest.raises(DocumentIngestionError) as read:
        _content(svc, record)
    assert read.value.code == "not_ready"
    assert _published(svc, record, job) is None
    # Set aside: never published by a later read either.
    assert _space(svc).staged_manifests(document_id=record.id, version_id=job.version_id) == []
    with pytest.raises(DocumentIngestionError):
        _content(svc, record)


def test_an_empty_staged_parse_of_a_ready_job_is_never_published(svc, monkeypatch):
    record, job, staged = _cut_short(svc, monkeypatch)
    staged.write_text("{}", encoding="utf-8")
    with pytest.raises(DocumentIngestionError):
        _content(svc, record)
    assert _published(svc, record, job) is None


def test_control_an_unchanged_cut_short_publication_is_made_at_the_first_read(svc, monkeypatch):
    record, job, _staged = _cut_short(svc, monkeypatch)
    assert TEXT in _content(svc, record)["text"]
    assert _published(svc, record, job) is not None


def test_the_worker_publishes_only_the_bytes_it_verified(svc, monkeypatch):
    """Replaced between the verification and the publication by another
    whole parse of the same version: the worker's publication refuses it."""
    record, job = _queued(svc)
    handlers = dict(svc.stage_handlers())
    verify = handlers[DocumentJobState.VERIFYING]

    def verify_then_replace(current, context):
        result = verify(current, context)
        (_j, _n, staged), = _space(svc).staged_manifests(document_id=record.id, version_id=current.version_id)
        staged.write_text(json.dumps(_manifest(str(record.id), str(current.version_id), "Deadline: 8 March")),
                          encoding="utf-8")
        return result

    handlers[DocumentJobState.VERIFYING] = verify_then_replace
    _run(svc, handlers)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    assert _published(svc, record, job) is None
    with pytest.raises(DocumentIngestionError):
        _content(svc, record)


# ── X7 ──────────────────────────────────────────────────────────────────────


def test_two_readers_repairing_one_publication_both_read_it(svc, monkeypatch):
    record, _job, _staged = _cut_short(svc, monkeypatch)
    real = SpaceStorage._staged_for
    both_chose = threading.Barrier(2, timeout=5)

    def choose_together(self, **kwargs):
        chosen = real(self, **kwargs)
        both_chose.wait()  # each has chosen the staged file before either moves it
        return chosen

    monkeypatch.setattr(SpaceStorage, "_staged_for", choose_together)

    def read(_n):
        try:
            return "ok" if "3 March" in _content(svc, record)["text"] else "wrong"
        except Exception as exc:  # noqa: BLE001 - the outcome is the assertion
            return type(exc).__name__

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(read, range(2))) == ["ok", "ok"]


# ── X8 ──────────────────────────────────────────────────────────────────────


def test_a_hung_publication_does_not_hold_the_worker(svc, monkeypatch):
    monkeypatch.setattr(worker_module, "_STALL_GRACE_S", 0.1)
    record, job = _queued(svc)
    claimed = svc.jobs.claim_next(owner="w", lease_seconds=5, tenant_id=TENANT)
    real = svc._publish_manifest
    entered, release = threading.Event(), threading.Event()

    def hung(*args):
        entered.set()
        release.wait(10)
        return real(*args)

    monkeypatch.setattr(svc, "_publish_manifest", hung)
    worker = DocumentWorker(svc.jobs, svc.stage_handlers(), lease_seconds=5, heartbeat_interval=0.5)

    async def scenario():
        run = asyncio.ensure_future(worker._process_claimed(claimed, "w"))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            started = time.monotonic()
            await asyncio.wait({run}, timeout=2)
            assert run.done(), "the worker waited for the publication"
            assert time.monotonic() - started < 1.5
        finally:
            release.set()
            await run

    asyncio.run(scenario())
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    assert TEXT in _content(svc, record)["text"]


def test_control_a_quick_publication_is_waited_for(svc):
    record, job = _queued(svc)
    _run(svc)
    assert _published(svc, record, job) is not None
    assert _space(svc).staged_manifests(document_id=record.id, version_id=job.version_id) == []


# ── D4: a parse an earlier build wrote in place ─────────────────────────────


def _in_place(svc, record, job, *, then=None):
    """Handlers whose parse lands where an earlier build wrote it (the
    version's manifest name), then *then*."""
    handlers = dict(svc.stage_handlers())
    parse = handlers[DocumentJobState.PARSING]

    def legacy(current, context):
        result = parse(current, context)
        (_j, _n, staged), = _space(svc).staged_manifests(document_id=record.id, version_id=current.version_id)
        staged.replace(staged.parent / f"{current.version_id}.json")
        if then is not None:
            then(current)
        return result

    handlers[DocumentJobState.PARSING] = legacy
    return handlers


def test_an_in_place_parse_of_a_cancelled_job_is_never_read_or_indexed(svc):
    record, job = _queued(svc)

    def cancel(current):
        svc.cancel_job(tenant_id=TENANT, job_id=current.id, actor_id="owner")

    _run(svc, _in_place(svc, record, job, then=cancel))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.CANCELLED
    assert _published(svc, record, job) is not None  # the earlier build's file is there
    for action in (lambda: _content(svc, record),
                   lambda: svc.index_document(tenant_id=TENANT, actor_id="owner", document_id=record.id,
                                              library_id="lib")):
        with pytest.raises(DocumentIngestionError) as refused:
            action()
        assert refused.value.code == "not_ready"


def test_control_an_in_place_parse_of_a_job_that_became_ready_is_read(svc):
    record, job = _queued(svc)
    _run(svc, _in_place(svc, record, job))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    assert TEXT in _content(svc, record)["text"]
