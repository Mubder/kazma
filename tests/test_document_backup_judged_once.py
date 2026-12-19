"""Retention judges a backup by its one verification, read once and whole.

Recheck 8 proved, on the round-eight rules (R7-3 PARTLY):

* R8-1 (Medium): retention keeps an older usable backup holding the only
  parse left of a version that needs reprocessing, unless a newer kept
  backup covers it. Coverage was read by opening each newer backup's
  manifest a SECOND time, after its verification; a read that failed then
  answered "it holds all of them", the older backup was deleted as covered,
  and no copy of the parse was left -- with no alert (SQLite and Postgres).
* R8-2 (Medium): what still needs reprocessing was the verification's list,
  cut at 50 entries for display; at 50 it read the backup's raw ready
  inventory instead -- which, with a SQLite catalog beside a Postgres
  queue, still names a deleted document's version that the verification
  had left out. The deleted document's old backup was then kept for ever.

The rule now: a verification answers, in full and for retention alone,
every version it found settled unresolved (filtered as it filtered them)
and every version whose parse the backup holds by the checksums it read
(``unresolved_versions``, ``parses_held``; never written into a manifest).
Retention reads neither again. A backup whose holdings are unknown covers
nothing, and one superseded with unknown holdings is kept.

Negative controls: with no read failure the older backup is kept (both
formats); with 49 live versions the deleted document's backup goes, as with
50 now.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest
from kazma_core.documents import backup as b
from kazma_core.documents import backup_pg as bp

from tests._as_request import in_space
from tests.test_document_backup_counts_only_proven import _recorded
from tests.test_document_backup_digests import _manifest, pg_store  # noqa: F401
from tests.test_document_backup_keeps_last_parse import _history
from tests.test_document_backup_retention_judged import alerts  # noqa: F401
from tests.test_document_legacy_publication_upgrade import _age, _answer, _legacy_in_place, _space
from tests.test_document_parse_published_when_ready import TENANT, _queued, svc  # noqa: F401


def _prune_with_the_second_read_refused(dest, good, new, rel, monkeypatch, verify, refuse) -> tuple[int, int]:
    """Retention over *good* (older, holding the only parse) and *new*
    (newer, verified, the version unresolved and its damaged parse left
    out), every read of *new*'s manifest after the first refused when
    *refuse*. ``(deleted, reads of new's manifest)``."""
    assert verify(new)["ok"] and verify(new)["unresolved"] and not (new / rel).exists()
    assert (good / rel).exists() and b._standing_of(verify(good)) in (b.VERIFIED, b.USABLE)
    _age(good, 1)
    reads: list[int] = []
    real = Path.read_text

    def once(path, *args, **kwargs):
        if path == new / "manifest.json":
            reads.append(1)
            if refuse and len(reads) > 1:
                raise PermissionError("a read refused after the verification")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", once)
        deleted = b.prune_backups(dest, [good, new], retention=1, verify=verify)
    return deleted, len(reads)


def _not_in_the_manifest(folder: Path) -> None:
    """The full sets are retention's alone: never written into a manifest."""
    stored, _why = b.read_backup_manifest(folder)
    assert not {"unresolved_versions", "parses_held"} & set(stored["verification"])


@pytest.mark.parametrize("refuse", [True, False], ids=["second_read_refused", "control_no_failure"])
def test_sqlite_retention_never_reads_a_backup_twice_to_judge_coverage(svc, tmp_path, monkeypatch, alerts, refuse):  # noqa: F811
    doc, job = _legacy_in_place(svc)
    dest = tmp_path / "backups"
    good, = _history(svc, dest, 1)
    place = _space(svc).locate_manifest(document_id=doc.id, version_id=job.version_id)
    place.write_bytes(b"{}")
    assert _answer(svc, doc) == "not_ready"
    newer = b.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=5)
    assert newer["ok"] and newer["left_out_damaged_unresolved"]
    deleted, reads = _prune_with_the_second_read_refused(
        dest, good, Path(newer["path"]), place.relative_to(svc.storage.root), monkeypatch,
        lambda path: b.verify_document_backup(backup_dir=path), refuse)
    assert deleted == 0 and good.exists()
    assert len(list(dest.rglob(place.name))) == 1  # the only parse left survives
    assert reads == 1 or not refuse  # the verification's own read; never a second
    _not_in_the_manifest(Path(newer["path"]))


@pytest.mark.parametrize("refuse", [True, False], ids=["second_read_refused", "control_no_failure"])
def test_postgres_retention_never_reads_a_backup_twice_to_judge_coverage(pg_store, tmp_path, monkeypatch, alerts, refuse):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    place = _recorded(pg_store)
    dest = tmp_path / "backups"
    first = b._perform_installed_pg_backup(dest, retention=5)
    assert first["ok"]
    _recorded(pg_store, sha="")
    psycopg.connect("stand-in")._refs["manifests"][0]["unresolved_reason"] = "damaged_manifest_unreadable"
    place.write_bytes(b"{}")
    newer = b._perform_installed_pg_backup(dest, retention=5)
    assert newer["ok"] and newer["left_out_damaged_unresolved"]
    deleted, reads = _prune_with_the_second_read_refused(
        dest, Path(first["path"]), Path(newer["path"]), place.relative_to(pg_store[0]), monkeypatch,
        bp.verify_pg_document_backup, refuse)
    assert deleted == 0 and Path(first["path"]).exists()
    assert len(list(dest.rglob(place.name))) == 1
    assert reads == 1 or not refuse
    _not_in_the_manifest(Path(newer["path"]))


def test_a_backup_whose_holdings_are_unknown_covers_nothing_and_is_kept_when_superseded(tmp_path):
    """The rule's own edges, by stand-in verifications: a kept backup that
    does not say what it holds covers nothing; a superseded one that does
    not say is kept while anything still needs reprocessing."""
    def made(name: str, age: float) -> Path:
        folder = tmp_path / name
        folder.mkdir()
        then = time.time() - age
        os.utime(folder, (then, then))
        return folder

    holder, silent, newest = made("holder", 300), made("silent", 200), made("newest", 100)
    pending = {"unresolved": ["d/v"], "unresolved_versions": ["d/v"], "parses_held": []}
    answers = {
        holder: {"ok": True, "usable": True, "unresolved_versions": [], "parses_held": ["d/v"]},
        silent: {"ok": True, "usable": True},  # says nothing of what it holds
        newest: {"ok": True, "usable": True, **pending},
    }
    deleted = b.prune_backups(tmp_path, list(answers), retention=1, verify=lambda path: answers[path])
    # "silent" may hold it: kept; "holder" is not covered by "silent": kept.
    assert deleted == 0 and holder.exists() and silent.exists()
    answers[silent] = {"ok": True, "usable": True, "parses_held": []}
    deleted = b.prune_backups(tmp_path, list(answers), retention=1, verify=lambda path: answers[path])
    # Negative control: once "silent" says it holds nothing, it goes; the holder stays.
    assert deleted == 1 and holder.exists() and not silent.exists()


def _hybrid_store(svc, monkeypatch, rows):  # noqa: F811
    """A SQLite catalog beside a Postgres queue whose answers are *rows*."""
    monkeypatch.setattr(b, "installed_document_backends", lambda: ("sqlite", "postgres"))
    monkeypatch.setattr("kazma_core.db.backend.get_database_url", lambda: "postgresql://stand-in/db")
    monkeypatch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: svc.storage.root)
    monkeypatch.setattr(b, "promoted_versions_from_postgres", lambda _dsn: {v for _t, _d, v in rows})
    monkeypatch.setattr(b, "_ready_versions_from_postgres", lambda _dsn: rows)


def _live_unresolved_versions(svc, doc, job, rows, n: int) -> None:  # noqa: F811
    """*n* more live documents of the catalog, each with a version the queue
    holds as settled unresolved."""
    with svc.jobs._lock, svc.jobs._conn as conn:
        conn.execute("BEGIN IMMEDIATE")
        columns = [row[1] for row in conn.execute("PRAGMA table_info(documents)")]
        fields = ", ".join("?" if name == "id" else "NULL" if name in ("deleted_at", "current_version_id")
                           else name for name in columns)
        for _ in range(n):
            d, v = str(uuid.uuid4()), str(uuid.uuid4())
            conn.execute("INSERT INTO documents SELECT " + fields + " FROM documents WHERE id = ?",  # noqa: S608
                         (d, str(doc.id)))
            conn.execute(
                """INSERT INTO document_versions(id, tenant_id, document_id, version_number, source_blob_id,
                       source_sha256, original_filename, mime_type, metadata_json, created_at)
                   SELECT ?, tenant_id, ?, 1, source_blob_id, source_sha256, original_filename, mime_type,
                          metadata_json, created_at FROM document_versions WHERE id = ?""",
                (v, d, str(job.version_id)))
            rows[TENANT, d, v] = "unresolved:no_parse"


@pytest.mark.parametrize("live", [50, 49], ids=["fifty_listed", "control_forty_nine"])
def test_a_deleted_documents_version_never_pins_an_old_backup_past_the_display_list(svc, tmp_path, monkeypatch, live):  # noqa: F811
    doc, job = _queued(svc)
    gone = (TENANT, str(doc.id), str(job.version_id))
    rows = {gone: "unresolved:in_place_differs"}
    _space(svc).write_manifest(document_id=doc.id, version_id=job.version_id,
                               manifest=_manifest(gone[1], gone[2], "Earlier parse"))
    _hybrid_store(svc, monkeypatch, rows)
    dest = tmp_path / "hybrid"
    first = b.perform_document_backup(dest_dir=dest, retention=1)
    assert first["ok"]
    old = Path(first["path"])
    _age(old, 2)
    with in_space(TENANT, "owner"):
        svc.delete_document(tenant_id=TENANT, actor_id="owner", document_id=doc.id)
    assert gone in rows  # the queue has no join to the catalog's deletion
    _live_unresolved_versions(svc, doc, job, rows, live)
    result = b.perform_document_backup(dest_dir=dest, retention=1)
    assert result["ok"], result
    assert not old.exists()  # the deleted document needs nothing kept
    checked = b.verify_document_backup(backup_dir=result["path"])
    key = "/".join(gone[1:])
    assert len(checked["unresolved"]) == min(live, 50) and key not in checked["unresolved"]
    if live >= 50:  # the full set, past the display list
        assert len(checked["unresolved_versions"]) == live and key not in checked["unresolved_versions"]
