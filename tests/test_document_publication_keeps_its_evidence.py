"""A publication keeps its staged evidence until its record is committed.

Recheck 8 proved (R8-3, High): on the Postgres queue the upgrade writes an
older build's record (``record_publication``) inside the publication guard's
transaction, and the move of the staged parse into place ran inside that
transaction too -- the replace, the REMOVAL of the staged file, a directory
sync. A rollback after the move (an aborted commit, or the sync failing)
lost the record but not the file operations: the stage, which was the
evidence, was gone, and the next read took whatever then stood in place as
an older build's parse in place (attempt None). A different, internally
valid parse put there before that read was published as the version's.

The rule now: the publication writes the recorded bytes in place BESIDE the
stage and never consumes it; the stage is retired only once the guard has
committed (``storage.retire_published_stages``). On a rollback the next read
finds the stage again: the same bytes in place are recorded from it, and a
different file in place disagrees with it -- the version needs reprocessing,
nothing of it is shown.

The queue here is the Postgres repository on psycopg_pool's own pool of fake
connections sharing one table (``tests/test_document_publication_one_connection.py``):
a commit that aborts is the pool's matter, not the server's. The same faults
against a real Postgres are in ``tests/test_document_failure_matrix.py``.

Negative controls: on the round-eight build the different file is published
(8 March); with no fault the version is published from the stage and the
stage is retired.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from kazma_core.documents import jobs_pg, storage
from kazma_core.documents.models import new_document_id

from tests.test_document_backup_digests import _manifest
from tests.test_document_legacy_publication_upgrade import _answer, _legacy_staged, _space
from tests.test_document_parse_published_when_ready import TENANT, svc  # noqa: F401

psycopg = pytest.importorskip("psycopg")

from tests.test_document_publication_one_connection import _Connection, _pool, _Table  # noqa: E402


def _on_the_stand_in_queue(doc, job) -> _Table:
    table = _Table()
    table.add(doc, job)
    return table


@pytest.mark.parametrize("fault", ["directory_sync", "commit_aborted"])
@pytest.mark.parametrize("next_in_place", ["the_same_bytes", "a_different_parse"])
def test_a_rolled_back_upgrade_never_publishes_what_stands_in_place(svc, monkeypatch, fault, next_in_place):  # noqa: F811
    doc, job, stage = _legacy_staged(svc, monkeypatch)
    expected = stage.read_bytes()
    assert b"3 March" in expected
    place = stage.with_name(f"{job.version_id}.json")
    table = _on_the_stand_in_queue(doc, job)
    row = table.rows[str(job.id)]
    with _pool(table, 2) as pool:
        pool.wait(timeout=5)
        monkeypatch.setattr(svc, "jobs", jobs_pg.PostgresDocumentJobRepository(pool, ensure_schema=False))
        with monkeypatch.context() as m:
            if fault == "directory_sync":
                def sync_fails(_folder):
                    raise OSError("directory sync failed after the replace")
                m.setattr(storage, "_sync_directory", sync_fails)
            else:
                real = _Connection.commit

                def aborted(conn):
                    if conn.pending:
                        conn.rollback()
                        raise psycopg.errors.SerializationFailure("transaction aborted at commit")
                    real(conn)
                m.setattr(_Connection, "commit", aborted)
            assert _answer(svc, doc) == "repository_unavailable"
        row = table.rows[str(job.id)]
        # Rolled back: no record -- and the evidence is still there.
        assert row["manifest_sha256"] == "" and row["published_attempt"] is None
        assert stage.read_bytes() == expected
        if next_in_place == "a_different_parse":
            place.write_text(json.dumps(_manifest(str(doc.id), str(job.version_id), "Different rendering 8 March")),
                             encoding="utf-8")
        answer = _answer(svc, doc)
        row = table.rows[str(job.id)]
    if next_in_place == "the_same_bytes":
        assert "3 March" in answer
        assert row["published_attempt"] == job.attempt and row["manifest_sha256"] == hashlib.sha256(expected).hexdigest()
        assert not stage.exists()  # retired once the record was committed
    else:
        # The stage and the file in place disagree: never published, settled
        # as needing reprocessing, every file kept.
        assert "8 March" not in answer and answer == "not_ready"
        assert row["unresolved_reason"] == "in_place_differs" and row["manifest_sha256"] == ""
        assert stage.read_bytes() == expected


def test_control_a_committed_publication_retires_its_stage(svc, monkeypatch):  # noqa: F811
    doc, job, stage = _legacy_staged(svc, monkeypatch)
    table = _on_the_stand_in_queue(doc, job)
    with _pool(table, 1) as pool:
        pool.wait(timeout=5)
        monkeypatch.setattr(svc, "jobs", jobs_pg.PostgresDocumentJobRepository(pool, ensure_schema=False))
        assert "3 March" in _answer(svc, doc)
    assert table.rows[str(job.id)]["published_attempt"] == job.attempt
    assert not stage.exists()


def test_the_stage_is_kept_while_an_outer_guard_has_not_committed(svc, monkeypatch):  # noqa: F811
    """A publication inside another document's guard commits with the
    outer one: until then its stage is still the evidence."""
    doc, job, stage = _legacy_staged(svc, monkeypatch)
    table = _on_the_stand_in_queue(doc, job)
    with _pool(table, 1) as pool:
        pool.wait(timeout=5)
        repo = jobs_pg.PostgresDocumentJobRepository(pool, ensure_schema=False)
        monkeypatch.setattr(svc, "jobs", repo)
        with repo.publication_guard(tenant_id=TENANT, document_id=new_document_id()):
            assert svc._settle_publication(TENANT, doc.id, job.version_id) is not None
            assert stage.exists()  # not committed yet
            assert repo.publication_guard_open()
        assert not repo.publication_guard_open()
    assert table.rows[str(job.id)]["published_attempt"] == job.attempt


def test_on_sqlite_a_failed_sync_after_the_move_keeps_the_stage_and_the_record_decides(svc, monkeypatch):  # noqa: F811
    """The SQLite queue commits the record before the move: a sync that
    fails after it leaves the record and the stage, and the next read
    publishes the recorded bytes even over a different file put in place."""
    doc, job, stage = _legacy_staged(svc, monkeypatch)
    expected = stage.read_bytes()
    place = stage.with_name(f"{job.version_id}.json")
    with monkeypatch.context() as m:
        m.setattr(storage, "_sync_directory", lambda _folder: (_ for _ in ()).throw(OSError("sync")))
        assert _answer(svc, doc) == "repository_unavailable"
    assert stage.read_bytes() == expected
    place.write_text(json.dumps(_manifest(str(doc.id), str(job.version_id), "Different rendering 8 March")),
                     encoding="utf-8")
    assert "3 March" in _answer(svc, doc)
    assert place.read_bytes() == expected and not stage.exists()
    assert _space(svc).recorded_manifest(document_id=doc.id, version_id=job.version_id,
                                         publication=svc.jobs.get(tenant_id=TENANT, job_id=job.id).publication)
