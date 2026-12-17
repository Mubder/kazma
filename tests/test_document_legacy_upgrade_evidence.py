"""An older build's ready version is recorded only with positive evidence.

Recheck 5 proved the upgrade of an older build's ready jobs (no record of
their published parse) still inferred which parse was published from what
survives:

* A3 (High): two ready jobs of one version -- the older one was recorded
  and published, the newer one's verified parse lost to garbage collection;
  and an older job's move overwrote a newer job's published parse when the
  two met (nothing serialized the upgrade, a first read and the worker).
* A4 (High): with the verified attempt's staged file gone, the upgrade took
  an older attempt -- a discarded draft -- and published it.
* A5 (Medium): rows an older build's trigger left with an attempt and no
  digest could never be recorded, and were never said.
* Z5 / Z3: a row with a malformed attempt or digest (text that is not a
  number, a BLOB, a NUL inside) raised while the rows were read, and the
  upgrade stopped there; the trigger let a BLOB digest and one with a NUL
  through.

The rules now (``ingestion._settle_publication``, ``_legacy_evidence``):
one authoritative job per version -- its newest ready job; an older one is
never published. A legacy job is recorded only from the old layout's parse
in place (nothing staged by the job beside it) or from exactly one parse
staged at the job's own attempt; anything ambiguous is never published,
keeps all its files, is said in the logs and on the Documents page as
needing reprocessing, and Retry rebuilds it from the stored original (or
says the original is not stored). Every move of a version's manifest is made
under the document's publication lock, after reading the record again.

The older build's state is made with this build's pipeline, then its record
removed with the triggers off (``unrecord``), or an older trigger put back.

Negative controls: positive evidence is recorded in either layout; a
reprocessed version is published and releases the older files.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest
import tests.test_document_parse_published_when_ready as seed
from kazma_core.documents import ingestion
from kazma_core.documents import worker as worker_module
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.jobs import DocumentJobRepository, _ensure_triggers
from kazma_core.documents.models import DocumentJobState, PublishedParse
from kazma_core.documents.storage import SpaceStorage

from tests._as_request import in_space
from tests.test_document_backup_digests import _manifest
from tests.test_document_legacy_publication_upgrade import (
    _age,
    _answer,
    _legacy_in_place,
    _legacy_staged,
    _space,
    unrecord,
)
from tests.test_document_parse_published_when_ready import TENANT, _queued, _run, svc  # noqa: F401

#: The trigger a build before recheck 4 made: it took an attempt alone.
_OLDER_TRIGGER = """CREATE TRIGGER document_jobs_published_once
BEFORE UPDATE OF published_attempt, manifest_sha256 ON document_jobs
WHEN OLD.manifest_sha256 <> '' OR NEW.state <> 'ready'
BEGIN
    SELECT RAISE(ABORT, 'a published parse is recorded once, by its ready job');
END"""


def _with_older_trigger(svc, *statements) -> None:
    """Rows written under the older build's trigger, then a start of this build."""
    with svc.jobs._lock, svc.jobs._conn as conn:
        conn.execute("DROP TRIGGER document_jobs_published_once")
        conn.execute(_OLDER_TRIGGER)
        for sql, params in statements:
            conn.execute(sql, params)
    DocumentJobRepository(svc.repository)  # a start of this build: its triggers back


def _forced(svc, job_id, attempt, sha) -> None:
    """A record written badly by hand, with the triggers off."""
    conn = svc.jobs._conn
    with svc.jobs._lock:
        conn.execute("DROP TRIGGER document_jobs_terminal_no_update")
        conn.execute("DROP TRIGGER document_jobs_published_once")
        conn.execute("UPDATE document_jobs SET published_attempt = ?, manifest_sha256 = ? WHERE id = ?",
                     (attempt, sha, str(job_id)))
        _ensure_triggers(conn)


def _listed(svc, record) -> dict:
    return next(row for row in svc.list_documents(tenant_id=TENANT, actor_id="owner")
                if row["document_id"] == str(record.id))


def _second_job(svc, record, job, *, job_id=None):
    """Another job of the same version, waiting for its parse."""
    second = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id, version_id=job.version_id,
                              idempotency_key=f"again-{job.id}", actor_id="owner", job_id=job_id)
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        second = svc.jobs.transition(tenant_id=TENANT, job_id=second.id, expected_state=second.state,
                                     expected_version=second.version, new_state=state)
    return second


def _cut_short_run(svc, monkeypatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_publish_manifest", lambda *_a: (_ for _ in ()).throw(OSError("crash")))
        _run(svc)


def _reprocess(svc, monkeypatch, job_id) -> dict:
    """Retry on the Documents page, then the worker."""
    monkeypatch.setattr(svc.service, "inspect_path",
                        lambda _path: SimpleNamespace(mime_type="text/plain", extension=".txt"))
    with in_space(TENANT, "owner"):
        successor = svc.retry_job(tenant_id=TENANT, actor_id="owner", job_id=job_id)
    _run(svc)
    return successor


def _staged_files(svc, record, job) -> list:
    return sorted(path.name for _j, _n, path in _space(svc).staged_manifests(document_id=record.id,
                                                                               version_id=job.version_id))


# ── A3: one authoritative job per version ───────────────────────────────────


def test_two_ready_jobs_of_a_version_are_never_published_and_need_reprocessing(svc, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="kazma_core.documents.ingestion")
    record, older, _stage = _legacy_staged(svc, monkeypatch)
    newer = _second_job(svc, record, older, job_id="ffffffff-ffff-4fff-bfff-ffffffffffff")
    monkeypatch.setattr(seed, "TEXT", "New processing 5 March")
    _cut_short_run(svc, monkeypatch)
    unrecord(svc, newer.id)
    staged = _staged_files(svc, record, older)
    assert len(staged) == 2

    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    for job in (older, newer):
        assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication is None
    assert _space(svc).read_manifest(document_id=record.id, version_id=older.version_id) is None
    # Every file is kept, through garbage collection too.
    for _j, _n, path in _space(svc).staged_manifests(document_id=record.id, version_id=older.version_id):
        _age(path)
    assert not svc.gc.collect().errors
    assert _staged_files(svc, record, older) == staged
    # Said: on the Documents page and in the log.
    row = _listed(svc, record)
    assert row["state"] == "needs_reprocessing" and row["source_stored"] is True
    assert any("several_ready_jobs" in r.getMessage() and "needs reprocessing" in r.getMessage()
               for r in caplog.records)
    # Negative control: Retry rebuilds it from the stored original, and the
    # rebuilt parse is the one published.
    monkeypatch.setattr(seed, "TEXT", "Rebuilt 9 March")
    successor = _reprocess(svc, monkeypatch, newer.id)
    assert svc.jobs.get(tenant_id=TENANT, job_id=successor["job_id"]).state is DocumentJobState.READY
    assert "Rebuilt 9 March" in _answer(svc, record)
    assert _listed(svc, record)["state"] == "ready"


def test_an_older_jobs_parse_never_replaces_the_newer_ones(svc, monkeypatch):
    record, older, _stage = _legacy_staged(svc, monkeypatch)
    newer = _second_job(svc, record, older)
    monkeypatch.setattr(seed, "TEXT", "New processing 5 March")
    _cut_short_run(svc, monkeypatch)
    assert svc.jobs.get(tenant_id=TENANT, job_id=newer.id).publication is not None
    assert svc.record_legacy_publications() == 0
    assert svc.jobs.get(tenant_id=TENANT, job_id=older.id).publication is None  # never recorded
    assert "5 March" in _answer(svc, record)
    assert "5 March" in _answer(svc, record)


def test_the_upgrade_and_the_worker_publish_one_at_a_time(svc, monkeypatch):
    """The probe's interleaving: the upgrade moves an older build's parse
    while a newer job becomes ready and publishes. Serialized under the
    document's publication lock, the newer job's parse is the one left."""
    monkeypatch.setattr(worker_module, "_STALL_GRACE_S", 0.2)
    record, older, _stage = _legacy_staged(svc, monkeypatch)
    newer = _second_job(svc, record, older)
    monkeypatch.setattr(seed, "TEXT", "New processing 5 March")
    real = SpaceStorage.publish_staged_manifest
    entered, release = threading.Event(), threading.Event()
    moved: list[tuple[str, float]] = []

    def paused(self, **kwargs):
        if kwargs["job_id"] == str(older.id):
            entered.set()
            assert release.wait(20)
        done = real(self, **kwargs)
        moved.append((kwargs["job_id"], time.monotonic()))
        return done

    monkeypatch.setattr(SpaceStorage, "publish_staged_manifest", paused)

    def release_once_the_newer_job_is_ready() -> None:
        """Let the upgrade's move go on only after the newer job is ready and
        has had time to publish, were nothing holding it back."""
        pause = threading.Event()
        for _ in range(400):
            if svc.jobs.get(tenant_id=TENANT, job_id=newer.id).state is DocumentJobState.READY:
                break
            pause.wait(0.05)
        pause.wait(0.5)
        release.set()

    upgrade = threading.Thread(target=svc.record_legacy_publications)
    upgrade.start()
    try:
        assert entered.wait(10)
        threading.Thread(target=release_once_the_newer_job_is_ready, daemon=True).start()
        _run(svc)  # the newer job: ready, then its publication
    finally:
        release.set()
        upgrade.join(30)
    assert [job for job, _at in moved] == [str(older.id), str(newer.id)], moved
    published = _space(svc).locate_manifest(document_id=record.id, version_id=older.version_id).read_bytes()
    assert svc.jobs.get(tenant_id=TENANT, job_id=newer.id).publication.holds(published)
    assert "5 March" in _answer(svc, record)


# ── A4: nothing is inferred from what survives ──────────────────────────────


def _lost_verified_attempt(svc, monkeypatch):
    """Attempt 1 left a discarded draft; attempt 2 was verified and made the
    job ready, its publication cut short; then the record (an older build's)
    and attempt 2's file are gone."""
    record, job = _queued(svc)
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id, attempt=(str(job.id), 1),
                               manifest=_manifest(str(record.id), str(job.version_id), "Discarded 1 March"))
    with svc.jobs._lock, svc.jobs._conn:
        svc.jobs._conn.execute("UPDATE document_jobs SET attempt = 1 WHERE id = ?", (str(job.id),))
    _cut_short_run(svc, monkeypatch)
    stages = {n: path for _j, n, path in _space(svc).staged_manifests(document_id=record.id,
                                                                       version_id=job.version_id)}
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).published_attempt == 2
    unrecord(svc, job.id)
    stages[2].unlink()
    return record, job, stages[1]


def test_a_lost_verified_attempt_never_publishes_an_older_draft(svc, monkeypatch):
    record, job, draft = _lost_verified_attempt(svc, monkeypatch)
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication is None
    _age(draft)
    assert not svc.gc.collect().errors
    assert draft.is_file()  # kept: the version is not settled
    assert _listed(svc, record)["state"] == "needs_reprocessing"
    # Negative control: reprocessing publishes a rebuilt parse, never the draft.
    _reprocess(svc, monkeypatch, job.id)
    text = _answer(svc, record)
    assert "3 March" in text and "Discarded" not in text


def test_a_parse_in_place_that_differs_from_the_jobs_staged_attempt_is_ambiguous(svc, monkeypatch):
    record, job, stage = _legacy_staged(svc, monkeypatch)
    _space(svc).write_manifest(document_id=record.id, version_id=job.version_id,
                               manifest=_manifest(str(record.id), str(job.version_id), "Earlier job 1 March"))
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    assert stage.is_file()


@pytest.mark.parametrize("layout", ["in_place", "staged"])
def test_control_positive_evidence_is_recorded_in_either_layout(svc, monkeypatch, layout):
    if layout == "in_place":
        record, job = _legacy_in_place(svc)
        expected = None
    else:
        record, job, _stage = _legacy_staged(svc, monkeypatch)
        expected = job.attempt
    assert svc.record_legacy_publications() == 1
    recorded = svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication
    assert recorded is not None and recorded.attempt == expected
    assert "3 March" in _answer(svc, record)
    assert _listed(svc, record)["state"] == "ready"


# ── A5: rows an older build's trigger left half-written ─────────────────────


def test_a_partial_record_an_older_trigger_left_is_routed_to_reprocessing(svc, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="kazma_core.documents.ingestion")
    record, job = _legacy_in_place(svc)
    update = "UPDATE document_jobs SET published_attempt = ? WHERE id = ?"
    _with_older_trigger(svc, (update, (7, str(job.id))), (update, (9, str(job.id))))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication_state == "partial"
    assert [svc.record_legacy_publications() for _ in range(2)] == [0, 0]
    assert _answer(svc, record) == "not_ready"
    with svc.jobs._lock:  # never completed by hand
        assert tuple(svc.jobs._conn.execute("SELECT published_attempt, manifest_sha256 FROM document_jobs "
                                            "WHERE id = ?", (str(job.id),)).fetchone()) == (9, "")
    assert _listed(svc, record)["state"] == "needs_reprocessing"
    assert any("partial_record" in r.getMessage() for r in caplog.records)
    _reprocess(svc, monkeypatch, job.id)
    assert "3 March" in _answer(svc, record)


# ── Z5 / Z3: a row written badly never stops the rest ───────────────────────


def test_a_malformed_attempt_never_stops_the_upgrade(svc, monkeypatch):
    first, first_job = _legacy_in_place(svc, "Deadline: 1 April 2027")
    second, second_job = _legacy_in_place(svc, "Deadline: 2 April 2027")
    bad, good = sorted([(first, first_job), (second, second_job)], key=lambda made: str(made[1].id))
    _with_older_trigger(svc, ("UPDATE document_jobs SET published_attempt = 'invalid' WHERE id = ?",
                              (str(bad[1].id),)))
    monkeypatch.setattr(ingestion, "_LEGACY_RECORD_BATCH", 1)
    assert svc.record_legacy_publications() == 1
    assert svc.jobs.get(tenant_id=TENANT, job_id=good[1].id).publication is not None
    assert "April 2027" in _answer(svc, good[0])
    assert _answer(svc, bad[0]) == "not_ready"
    assert _listed(svc, bad[0])["state"] == "needs_reprocessing"


@pytest.mark.parametrize("value", [b"a" * 64, "a" * 64 + "\x00x", "a" * 63 + "\x00"])
def test_a_digest_that_is_not_64_hex_characters_of_text_is_refused(svc, value):
    _record, job = _legacy_in_place(svc)
    with svc.jobs._lock, pytest.raises(sqlite3.DatabaseError, match="recorded once"):
        svc.jobs._conn.execute("UPDATE document_jobs SET manifest_sha256 = ? WHERE id = ?", (value, str(job.id)))
    with pytest.raises(ValueError):
        PublishedParse(None, value)  # what record_publication takes
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication_state == "unrecorded"


@pytest.mark.parametrize(("attempt", "sha"), [(None, b"a" * 64), (None, "a" * 64 + "\x00x"), ("x", "a" * 64)])
def test_a_record_written_badly_reads_as_malformed_and_is_never_published(svc, attempt, sha):
    record, job = _legacy_in_place(svc)
    _forced(svc, job.id, attempt, sha)
    ready = svc.jobs.ready_parse(tenant_id=TENANT, document_id=record.id, version_id=job.version_id)
    assert ready.state == "malformed" and ready.publication is None
    assert svc.record_legacy_publications() == 0
    assert _answer(svc, record) == "not_ready"
    assert _listed(svc, record)["state"] == "needs_reprocessing"


def test_control_a_whole_record_is_taken(svc):
    _record, job = _legacy_in_place(svc)
    assert svc.jobs.record_publication(tenant_id=TENANT, job_id=job.id, publication=PublishedParse(0, "c" * 64))
    with pytest.raises(ValueError):
        PublishedParse(True, "c" * 64)


# ── the original is not stored: said clearly ────────────────────────────────


def test_a_version_whose_original_is_not_stored_says_so(svc, monkeypatch):
    record, job, _draft = _lost_verified_attempt(svc, monkeypatch)
    version = svc.repository.get_version(tenant_id=TENANT, version_id=job.version_id)
    for kind in ("originals", "quarantine"):
        _space(svc).locate_blob(kind=kind, sha256=version.source_sha256).unlink(missing_ok=True)
    row = _listed(svc, record)
    assert row["state"] == "needs_reprocessing" and row["source_stored"] is False
    detail = svc.get_document_detail(tenant_id=TENANT, actor_id="owner", document_id=record.id)
    flagged = [j for j in detail["jobs"] if j.get("needs_reprocessing")]
    assert [j["job_id"] for j in flagged] == [str(job.id)] and flagged[0]["source_stored"] is False
    with in_space(TENANT, "owner"), pytest.raises(DocumentIngestionError) as refused:
        svc.retry_job(tenant_id=TENANT, actor_id="owner", job_id=job.id)
    assert refused.value.code == "source_not_stored"


def test_the_words_are_in_both_languages():
    from kazma_ui.i18n.catalog.documents import TRANSLATIONS

    for key in ("documents.state_needs_reprocessing", "documents.reprocess_hint", "documents.source_not_stored"):
        assert TRANSLATIONS[key]["en"] and TRANSLATIONS[key]["ar"] and TRANSLATIONS[key]["en"] != TRANSLATIONS[key]["ar"]
