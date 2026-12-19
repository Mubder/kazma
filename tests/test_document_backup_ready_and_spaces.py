"""What a document backup requires: each space's own promotions, and the
manifest of every ready version even when the job queue is elsewhere.

* Promotions were collected by digest alone. Two spaces holding the same
  bytes, one validated (its source in ``originals``) and one still only in
  quarantine (a retryable validation outage), made both backups demand the
  second space's ``originals`` copy, which does not exist: a correct store
  failed its backup. Promotions are a space's own ``(tenant, digest)`` now,
  on both backends.
* With a SQLite catalog beside a Postgres queue the snapshot has no jobs,
  and the backup required ready manifests only from a local jobs table: a
  ready document's only manifest could be gone and the backup verified (the
  restore then said "not finished processing"). The queue's ready versions
  are recorded beside the promotions and their manifests are required.

The Postgres queue is played by the two reads the backup makes of it (no
server); the catalog is a real SQLite store.

Negative controls: with the manifest present the mixed backup verifies; one
space's own promotion still requires its ``originals`` copy.
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest
from kazma_core.documents import backup
from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.storage import blob_rel, manifest_rel
from kazma_core.spaces import scope

from tests._as_request import in_space
from tests._documents_seed import seed_document, seeded_service

A, B = "acme", "globex"
BODY = b"Same contract bytes in two spaces."


@pytest.fixture
def svc(tmp_path):
    service = seeded_service(tmp_path / "store")
    try:
        yield service
    finally:
        service.close()


def _validated(svc, job_id: str, tenant: str) -> None:
    """The job's source left quarantine (the validated event)."""
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        job = svc.jobs.get(tenant_id=tenant, job_id=job_id)
        svc.jobs.transition(tenant_id=tenant, job_id=job.id, expected_state=job.state,
                            expected_version=job.version, new_state=state, stage=state.value)


def _intake(svc, tenant: str, *, promote: bool) -> str:
    """A version of BODY in *tenant*'s folder: quarantine, and its original
    when *promote*. Returns the job id."""
    with in_space(tenant, "owner"):
        space = svc.storage.for_space(tenant)
        stored = space.put_stream(io.BytesIO(BODY), kind="quarantine", max_bytes=1 << 20)
        if promote:
            space.put_stream(io.BytesIO(BODY), kind="originals", max_bytes=1 << 20)
        blob = svc.repository.register_blob(tenant_id=tenant, sha256=stored.sha256, byte_size=len(BODY),
                                            storage_kind="quarantine")
        record = svc.repository.create_document(tenant_id=tenant, owner_id="owner", title="contract")
        version = svc.repository.create_version(
            tenant_id=tenant, document_id=record.id, actor_id="owner", source_blob_id=blob.id,
            source_sha256=stored.sha256, original_filename="c.txt", mime_type="text/plain")
        job = svc.jobs.enqueue(tenant_id=tenant, workspace_id="w", document_id=record.id,
                               version_id=version.id, idempotency_key=f"k-{version.id}", actor_id="owner")
        if promote:
            _validated(svc, str(job.id), tenant)
        return stored.sha256


def test_one_spaces_promotion_does_not_require_anothers_original(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(scope, "_enforced", True)
    sha = _intake(svc, A, promote=True)
    _intake(svc, B, promote=False)
    root = svc.storage.root
    assert (root / blob_rel(A, "originals", sha)).is_file()
    assert (root / blob_rel(B, "quarantine", sha)).is_file()
    assert not (root / blob_rel(B, "originals", sha)).exists()
    refs, _versions = backup._read_references(root / "documents.db", snapshot=False)
    assert (A, sha, "originals") in refs
    assert (B, sha, "quarantine") in refs and (B, sha, "originals") not in refs
    report = backup.perform_document_backup(storage_root=root, dest_dir=tmp_path / "backups")
    assert report["ok"], report["verification"]


def test_control_a_spaces_own_promotion_requires_its_original(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(scope, "_enforced", True)
    sha = _intake(svc, A, promote=True)
    (svc.storage.root / blob_rel(A, "originals", sha)).unlink()
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=tmp_path / "backups")
    assert report["ok"] is False
    assert blob_rel(A, "originals", sha) in report["verification"]["missing"]


# ── a SQLite catalog beside a Postgres queue ───────────────────────────────


def _mixed(svc, monkeypatch, *, keep_manifest: bool):
    seeded = seed_document(svc, tenant_id="default", owner="owner", marker="ready before the backup")
    # What its ready transition recorded of the published parse: the queue's.
    recorded = svc.jobs.get(tenant_id="default", job_id=seeded.job_id).manifest_sha256
    assert recorded
    root = svc.storage.root
    svc.close()
    # The queue is in Postgres: the catalog file holds no jobs.
    with sqlite3.connect(root / "documents.db") as conn:
        conn.execute("DROP TABLE IF EXISTS document_job_events")
        conn.execute("DROP TABLE IF EXISTS document_jobs")
    if not keep_manifest:
        (root / manifest_rel("default", seeded.document_id, seeded.version_id)).unlink()
    monkeypatch.setattr(backup, "installed_document_backends", lambda: ("sqlite", "postgres"))
    monkeypatch.setattr("kazma_core.db.backend.get_database_url", lambda: "postgresql://stand-in/db")
    monkeypatch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: root)
    monkeypatch.setattr(backup, "promoted_versions_from_postgres", lambda _dsn: {seeded.version_id})
    monkeypatch.setattr(backup, "_ready_versions_from_postgres",
                        lambda _dsn: {("default", seeded.document_id, seeded.version_id): recorded})
    return seeded


def test_mixed_backends_a_ready_documents_missing_manifest_fails_the_backup(svc, tmp_path, monkeypatch):
    seeded = _mixed(svc, monkeypatch, keep_manifest=False)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"] is False, report
    assert manifest_rel("default", seeded.document_id, seeded.version_id) in report["verification"]["missing"]
    # Verified again later from what the backup recorded.
    assert not backup.verify_document_backup(backup_dir=report["path"])["ok"]


def test_mixed_backends_control_the_manifest_present_verifies(svc, tmp_path, monkeypatch):
    _mixed(svc, monkeypatch, keep_manifest=True)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"], report
    assert report["jobs_backend"] == "postgres" and report["ready_versions"]
    assert backup.verify_document_backup(backup_dir=report["path"])["ok"]
