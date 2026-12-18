"""Every step of every multi-step documents operation, failed in turn.

Eight outside rechecks of the documents audit each closed its findings and
turned up new ones, almost all where a step failed part way: a rollback
after a file moved (R8-3), a second read that failed (R8-1), a copy that
could not be removed (R8-4), a listing that failed (recheck 6, B3). This is
the class gate: one parametrised test per operation the audit rounds added
or changed, run on SQLite and on Postgres, failing each file step,
statement, commit and process of it in turn (``tests/_document_failure_points.py``)
and holding the store, as the failure left it, to four invariants:

1. no unproven parse becomes readable -- a read answers the verified text or
   an error, a version is recorded only from its evidence, and no fault
   settles a provable version as needing reprocessing;
2. the last good backup and the last readable parse survive;
3. nothing half-written is left as if complete -- no file at a reader's name
   that is not whole, no backup folder judged other than it was, no
   partial folder left behind;
4. the operation run again, with no failure, succeeds.

The operations: publication and its guard (a publication a crash cut short,
an older build's staged parse), settlement and ``unresolved_reason``, the
legacy upgrade and its cursor, garbage collection's decisions, backup build
and verify, retention pruning, restore and its post-check, and the
migration export.

SQLite runs here; Postgres runs each operation in a child process on a
private database of the server ``KAZMA_DATABASE_URL`` names
(``KAZMA_TEST_ALLOW_REAL_DB=1``), the catalog and the queue both there, the
second lock armed in it when ``KAZMA_TEST_SECOND_LOCK=armed``. The matrix is
printed (``-s``) and kept as the test's ``matrix`` property.

Negative controls (``test_control_*``): a regression an earlier round left
is put back and the matrix, narrowed to the steps that reach it, finds it --
a pruned backup removed where it stood (judged damaged, or kept unknown for
ever, under its own name), a copy cut short at its own name (an import run
again skips it as whole), a failed Postgres restore left in its target, and
round eight's publication that removed its staged evidence before the
guard's commit (R8-3).
"""

from __future__ import annotations

import hashlib
import io
import json
import multiprocessing
import os
import shutil
import sqlite3
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import (
    BlockType,
    DocumentBlock,
    DocumentIR,
    DocumentJobState,
    DocumentPage,
    Provenance,
    ir_digest,
)
from kazma_core.documents.worker import StageContext

from tests import _document_failure_points as points
from tests._as_request import in_space, tests_own

OWNER = "owner"
_TO_VERIFYING = (
    DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE,
    DocumentJobState.PARSING, DocumentJobState.NORMALIZING, DocumentJobState.INDEXING,
    DocumentJobState.VERIFYING,
)
_ERRORS = ("not_ready", "repository_unavailable")


# ── documents, as each shape leaves its rows and files ─────────────────────


@dataclass
class Doc:
    tenant: str
    doc: str
    ver: str
    job: str
    attempt: int
    marker: str
    verified: bytes  # the parse its verification read (or the older build's in place)
    shape: str
    other: bytes = b""  # a different whole parse put in place (legacy_differs)


def _ir(doc: Any, ver: Any, marker: str, sha: str) -> DocumentIR:
    return DocumentIR(
        document_id=doc, version_id=ver,
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, marker),)),),
        provenance=Provenance(source="note.txt", parser="seed", parser_version="1", metadata={"sha256": sha}),
        metadata={"source_sha256": sha, "language": "en"},
    )


def _payload(ir: DocumentIR) -> dict:
    return {"policy_revision": "seed", "ir": ir.to_dict(), "ir_sha256": ir_digest(ir)}


def _walk(svc, tenant: str, job, states) -> Any:
    for state in states:
        job = svc.jobs.transition(tenant_id=tenant, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    return job


def make_doc(svc, tenant: str, shape: str, marker: str | None = None) -> Doc:
    """One version of *shape*: ``published``; ``cut_short`` (ready and
    recorded, its publication cut short: staged only); an older build's
    ready job with no record -- ``legacy_in_place``, ``legacy_staged``,
    ``legacy_no_parse``, ``legacy_differs`` (staged, and a different whole
    parse in place)."""
    marker = marker or f"{shape} note {uuid.uuid4().hex[:8]} 3 March"
    with in_space(tenant, OWNER):
        body = marker.encode("utf-8")
        sha = hashlib.sha256(body).hexdigest()
        space = svc.storage.for_space(tenant)
        space.put_stream(io.BytesIO(body), kind="originals", max_bytes=1 << 20)
        blob = svc.repository.register_blob(tenant_id=tenant, sha256=sha, byte_size=len(body),
                                            storage_kind="originals")
        record = svc.repository.create_document(tenant_id=tenant, owner_id=OWNER, title=f"note {marker[:20]}",
                                                metadata={"original_filename": "note.txt", "workspace_id": "w"})
        version = svc.repository.create_version(
            tenant_id=tenant, document_id=record.id, actor_id=OWNER, source_blob_id=blob.id,
            source_sha256=sha, original_filename="note.txt", mime_type="text/plain")
        job = svc.jobs.enqueue(tenant_id=tenant, workspace_id="w", document_id=record.id, version_id=version.id,
                               idempotency_key=f"m-{version.id}", actor_id=OWNER)
        ir = _ir(record.id, version.id, marker, sha)
        other = b""
        if shape in ("legacy_in_place", "legacy_no_parse"):
            if shape == "legacy_in_place":
                space.write_manifest(document_id=record.id, version_id=version.id, manifest=_payload(ir))
            job = _walk(svc, tenant, job, (*_TO_VERIFYING, DocumentJobState.READY))
        elif shape in ("legacy_staged", "legacy_differs"):
            svc._write_manifest(job, ir)
            job = _walk(svc, tenant, job, (*_TO_VERIFYING, DocumentJobState.READY))
            if shape == "legacy_differs":
                elsewhere = _ir(record.id, version.id, marker.replace("3 March", "8 March"), sha)
                path = space.write_manifest(document_id=record.id, version_id=version.id, manifest=_payload(elsewhere))
                other = path.read_bytes()
        else:
            svc._write_manifest(job, ir)
            job = _walk(svc, tenant, job, _TO_VERIFYING)
            verified = svc._stage_verify(job, StageContext(threading.Event()))
            assert verified.next_state is DocumentJobState.READY and verified.publication is not None
            job = svc.jobs.transition(tenant_id=tenant, job_id=job.id, expected_state=job.state,
                                      expected_version=job.version, new_state=DocumentJobState.READY,
                                      stage="ready", publication=verified.publication)
            if shape == "published":
                assert verified.after_commit()
        if shape == "legacy_no_parse":
            data = b""
        elif shape == "legacy_in_place":
            data = space.locate_manifest(document_id=record.id, version_id=version.id).read_bytes()
        else:
            data = _stage(svc, tenant, str(record.id), str(version.id), str(job.id), int(job.attempt)) or b""
            if shape == "published":
                data = space.locate_manifest(document_id=record.id, version_id=version.id).read_bytes()
        assert shape == "legacy_no_parse" or data, shape
        return Doc(tenant, str(record.id), str(version.id), str(job.id), int(job.attempt), marker, data, shape,
                   other)


def _stage(svc, tenant: str, doc: str, ver: str, job: str, attempt: int) -> bytes | None:
    for job_id, n, path in svc.storage.for_space(tenant).staged_manifests(document_id=doc, version_id=ver):
        if job_id == job and n == attempt:
            return path.read_bytes()
    return None


def _stages(svc, d: Doc) -> list[Path]:
    return [path for job_id, _n, path in svc.storage.for_space(d.tenant).staged_manifests(
        document_id=d.doc, version_id=d.ver) if job_id == d.job]


def _in_place(svc, d: Doc) -> bytes | None:
    path = svc.storage.for_space(d.tenant).locate_manifest(document_id=d.doc, version_id=d.ver)
    return path.read_bytes() if path.is_file() else None


def read(svc, d: Doc) -> str:
    with in_space(d.tenant, OWNER):
        try:
            return str(svc.get_content(tenant_id=d.tenant, actor_id=OWNER, document_id=d.doc)["text"])
        except DocumentIngestionError as exc:
            return exc.code


def job_of(svc, d: Doc):
    with in_space(d.tenant, OWNER):
        return svc.jobs.get(tenant_id=d.tenant, job_id=d.job)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _age_files(root: Path, days: float = 3) -> None:
    then = time.time() - days * 86400
    for path in root.rglob("*"):
        if path.is_file():
            os.utime(path, (then, then))


# ── the stores a case runs on ─────────────────────────────────────────────


class Stores:
    """Where a backend's cases live: one store per operation, prepared once
    (SQLite: its own file; Postgres, in the child: the child's database and
    one storage root), a space per case."""

    def __init__(self, backend: str, base: Path) -> None:
        self.backend = backend
        self.base = base
        self.shared = base / "shared-store"

    def service(self):
        from tests._documents_seed import seeded_service

        return seeded_service(self.shared)

    @staticmethod
    def tenant() -> str:
        return f"m-{uuid.uuid4().hex[:10]}"


class _Case(SimpleNamespace):
    pass


class _ServiceOp(points.Operation):
    def __init__(self, stores: Stores) -> None:
        self.stores = stores
        self.svc: Any = None

    def prepare(self, base: Path) -> None:
        self.svc = self.stores.service()

    def finish(self) -> None:
        if self.svc is not None:
            self.svc.close()


# ── 1. publication and its guard ──────────────────────────────────────────


def _publication_state(svc, d: Doc, text: str | None) -> list[str]:
    """The publication invariants of one provable version (cut_short,
    legacy_staged, legacy_in_place, published)."""
    found: list[str] = []
    if text is not None and text not in _ERRORS and d.marker not in text:
        found.append(f"{d.shape}: read {text[:40]!r}, not its verified parse")
    job = job_of(svc, d)
    if job.unresolved_reason:
        found.append(f"{d.shape}: a provable version settled as needing reprocessing ({job.unresolved_reason})")
    here = _in_place(svc, d)
    if here is not None and here != d.verified:
        found.append(f"{d.shape}: the version's manifest holds bytes that are not its verified parse")
    if here is None and d.shape in ("legacy_in_place", "published"):
        found.append(f"{d.shape}: its parse in place is gone")
    record = job.publication
    staged = _stage(svc, d.tenant, d.doc, d.ver, d.job, d.attempt)
    if record is None:
        if d.shape in ("cut_short", "published"):
            found.append(f"{d.shape}: its committed record was lost")
        elif d.shape == "legacy_staged" and staged != d.verified:
            found.append("legacy_staged: no record, and its staged evidence is gone")
    else:
        if record.sha256 != _sha(d.verified):
            found.append(f"{d.shape}: recorded a parse other than its evidence")
        if here != d.verified and staged != d.verified:
            found.append(f"{d.shape}: the recorded parse survives nowhere")
    return found


class Publication(_ServiceOp):
    name = "publication"

    def case(self, folder: Path) -> Any:
        svc, tenant = self.svc, self.stores.tenant()
        return _Case(svc=svc, docs=[make_doc(svc, tenant, "cut_short"), make_doc(svc, tenant, "legacy_staged")])

    def run(self, case: Any) -> Any:
        return [read(case.svc, d) for d in case.docs]

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        texts = outcome or [None] * len(case.docs)
        return [p for d, t in zip(case.docs, texts, strict=True) for p in _publication_state(case.svc, d, t)]

    def after_retry(self, case: Any) -> list[str]:
        found = []
        for d in case.docs:
            text = read(case.svc, d)
            if d.marker not in text:
                found.append(f"{d.shape}: after the retry it reads {text!r}")
            found += _publication_state(case.svc, d, text)
            # A stage the retry could not retire is garbage collection's, by
            # the same rule: only the recorded bytes, beside the same in place.
            if any(path.read_bytes() != d.verified for path in _stages(case.svc, d)):
                found.append(f"{d.shape}: a stage other than the recorded parse was left")
        return found


# ── 2. settlement and unresolved_reason ───────────────────────────────────


_REASON = {"legacy_no_parse": "no_parse", "legacy_differs": "in_place_differs"}


def _settlement_state(svc, d: Doc, text: str | None, files: dict) -> list[str]:
    found = []
    if text is not None and text not in _ERRORS:
        found.append(f"{d.shape}: an ambiguous version was read ({text[:40]!r})")
    job = job_of(svc, d)
    if job.publication is not None or job.manifest_sha256:
        found.append(f"{d.shape}: an ambiguous version was recorded")
    if job.unresolved_reason not in ("", _REASON[d.shape]):
        found.append(f"{d.shape}: settled for the wrong reason ({job.unresolved_reason})")
    now = {"stage": _stage(svc, d.tenant, d.doc, d.ver, d.job, d.attempt), "in_place": _in_place(svc, d)}
    if now != files:
        found.append(f"{d.shape}: a file of a version that needs reprocessing changed")
    return found


class Settlement(_ServiceOp):
    name = "settlement"

    def case(self, folder: Path) -> Any:
        svc, tenant = self.svc, self.stores.tenant()
        docs = [make_doc(svc, tenant, "legacy_no_parse"), make_doc(svc, tenant, "legacy_differs")]
        files = [{"stage": _stage(svc, d.tenant, d.doc, d.ver, d.job, d.attempt), "in_place": _in_place(svc, d)}
                 for d in docs]
        return _Case(svc=svc, docs=docs, files=files)

    def run(self, case: Any) -> Any:
        return [read(case.svc, d) for d in case.docs]

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        texts = outcome or [None] * len(case.docs)
        return [p for d, t, f in zip(case.docs, texts, case.files, strict=True)
                for p in _settlement_state(case.svc, d, t, f)]

    def after_retry(self, case: Any) -> list[str]:
        found = []
        for d, files in zip(case.docs, case.files, strict=True):
            text = read(case.svc, d)
            found += _settlement_state(case.svc, d, text, files)
            if job_of(case.svc, d).unresolved_reason != _REASON[d.shape]:
                found.append(f"{d.shape}: not settled after the retry")
            with in_space(d.tenant, OWNER):
                need = case.svc.reprocessing_needed(d.tenant, d.doc, d.ver)
            if not need or need["reason"] != _REASON[d.shape] or not need["source_stored"]:
                found.append(f"{d.shape}: says {need!r} of needing reprocessing")
        return found


# ── 3. the legacy upgrade and its cursor ──────────────────────────────────


class Upgrade(_ServiceOp):
    name = "upgrade"
    SHAPES = ("legacy_in_place", "legacy_staged", "legacy_no_parse", "legacy_differs", "published")

    def case(self, folder: Path) -> Any:
        svc, tenant = self.svc, self.stores.tenant()
        docs = [make_doc(svc, tenant, shape) for shape in self.SHAPES]
        files = {d.doc: {"stage": _stage(svc, d.tenant, d.doc, d.ver, d.job, d.attempt), "in_place": _in_place(svc, d)}
                 for d in docs}
        return _Case(svc=svc, docs=docs, files=files)

    def run(self, case: Any) -> Any:
        from kazma_core.documents import ingestion

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ingestion, "_LEGACY_RECORD_BATCH", 2)  # the cursor pages
            return case.svc.record_legacy_publications()

    def _state(self, case: Any) -> list[str]:
        found = []
        for d in case.docs:
            if d.shape in _REASON:
                found += _settlement_state(case.svc, d, None, case.files[d.doc])
            else:
                found += _publication_state(case.svc, d, None)
        return found

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        return self._state(case)

    def after_retry(self, case: Any) -> list[str]:
        self.run(case)
        found = self._state(case)
        for d in case.docs:
            job = job_of(case.svc, d)
            if d.shape in _REASON:
                if job.unresolved_reason != _REASON[d.shape]:
                    found.append(f"{d.shape}: not settled by the upgrade run again")
            elif job.publication is None:
                found.append(f"{d.shape}: not recorded by the upgrade run again")
            text = read(case.svc, d)
            if (d.marker in text) is (d.shape in _REASON):
                found.append(f"{d.shape}: reads {text[:40]!r} after the upgrade")
        return found


# ── 4. garbage collection's decisions ─────────────────────────────────────


class GarbageCollection(_ServiceOp):
    name = "gc"

    def case(self, folder: Path) -> Any:
        svc, tenant = self.svc, self.stores.tenant()
        published = make_doc(svc, tenant, "published")
        legacy = make_doc(svc, tenant, "legacy_staged")
        space = svc.storage.for_space(tenant)
        draft = space.write_manifest(document_id=published.doc, version_id=published.ver,
                                     manifest=json.loads(published.verified), attempt=(published.job, 7))
        orphan = space.write_manifest(document_id=published.doc, version_id=published.ver,
                                      manifest=json.loads(published.verified), attempt=(str(uuid.uuid4()), 1))
        _age_files(Path(svc.storage.root))
        keep = {p: p.read_bytes() for p in Path(svc.storage.root).rglob("*")
                if p.is_file() and ("originals" in p.parts or p.name.endswith(".json")) and p not in (draft, orphan)}
        return _Case(svc=svc, docs=[published, legacy], drafts=[draft, orphan], keep=keep)

    def run(self, case: Any) -> Any:
        return case.svc.gc.collect()

    def _state(self, case: Any) -> list[str]:
        found = []
        for path, data in case.keep.items():
            if not path.is_file() or path.read_bytes() != data:
                found.append(f"garbage collection removed or changed a file in use: {path.name}")
        found += [p for d in case.docs for p in _publication_state(case.svc, d, None)]
        legacy = case.docs[1]
        job = job_of(case.svc, legacy)
        if job.publication is not None or job.unresolved_reason:
            found.append("garbage collection settled a version")
        return found

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        return self._state(case)

    def after_retry(self, case: Any) -> list[str]:
        case.svc.gc.collect()
        found = self._state(case)
        found += [f"a draft nobody can show was kept: {p.name}" for p in case.drafts if p.exists()]
        for d in case.docs:
            if d.marker not in read(case.svc, d):
                found.append(f"{d.shape}: not readable after garbage collection")
        return found


# ── backups: the shared parts ─────────────────────────────────────────────


def _verify(folder: Path) -> dict:
    from kazma_core.documents import backup, backup_pg

    if folder.name.startswith("document-pg-"):
        return backup_pg.verify_pg_document_backup(folder)
    return backup.verify_document_backup(backup_dir=folder)


def _finals(dest: Path) -> list[Path]:
    return sorted((p for p in dest.iterdir() if p.is_dir() and p.name.startswith("document-")),
                  key=lambda p: p.stat().st_mtime) if dest.is_dir() else []


def _leftovers(dest: Path, *, allowed: tuple[str, ...] = ()) -> list[str]:
    """What is beside the backups that is not one: a partial run, a pruned
    folder whose removal was cut short. Neither is named as a backup (none
    is judged as one); *allowed* names the suffixes a failure may leave."""
    if not dest.is_dir():
        return []
    return sorted(p.name for p in dest.iterdir() if p.name.startswith(".") and not p.name.endswith(allowed))


#: What a failure may leave beside the backups, said in the log: a partial
#: run whose folder could not be removed (swept once abandoned for a day),
#: a pruned folder whose removal was cut short (swept at the next run).
_SAID = (".partial", ".deleting")


def _perform(stores: Stores, svc, dest: Path, retention: int) -> dict:
    from kazma_core.documents import backup

    if stores.backend == "sqlite":
        return backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=retention)
    return backup.perform_document_backup(dest_dir=dest, retention=retention)


def _holds(folder: Path, d: Doc) -> bool:
    return any(path.is_file() and path.read_bytes() == d.verified
               for path in folder.rglob(f"{d.ver}.json"))


# ── 5. backup build and verify ────────────────────────────────────────────


class Backup(_ServiceOp):
    name = "backup"

    def prepare(self, base: Path) -> None:
        super().prepare(base)
        svc, tenant = self.svc, self.stores.tenant()
        published = make_doc(svc, tenant, "published")
        needs = make_doc(svc, tenant, "legacy_in_place")
        place = svc.storage.for_space(tenant).locate_manifest(document_id=needs.doc, version_id=needs.ver)
        place.write_bytes(b"{}")  # damaged: settled as needing reprocessing at its read
        assert read(svc, needs) == "not_ready"
        good = _perform(self.stores, svc, base / "template", retention=5)
        assert good["ok"], good.get("error") or good.get("verification")
        self.template = SimpleNamespace(good=Path(good["path"]), docs=[published, needs], damaged=place)

    def case(self, folder: Path) -> Any:
        dest = folder / "backups"
        dest.mkdir(parents=True)
        good = dest / self.template.good.name
        shutil.copytree(self.template.good, good)
        then = time.time() - 86400
        os.utime(good, (then, then))
        return _Case(svc=self.svc, docs=self.template.docs, dest=dest, good=good, damaged=self.template.damaged,
                     partials=set())

    def run(self, case: Any) -> Any:
        return _perform(self.stores, case.svc, case.dest, retention=1)

    def _state(self, case: Any, outcome: Any, *, after_failure: bool) -> list[str]:
        found = []
        finals = _finals(case.dest)
        verified = [f for f in finals if _verify(f)["ok"]]
        if not case.good.exists() and not [f for f in verified if f != case.good]:
            found.append("the last good backup was removed with no newer verified one")
        for folder in verified:
            if not _holds(folder, case.docs[0]):
                found.append(f"a backup verified without the published parse: {folder.name}")
        if isinstance(outcome, dict) and outcome.get("ok") and not _verify(Path(outcome["path"]))["ok"]:
            found.append("a run said ok of a backup that does not verify")
        left = _leftovers(case.dest, allowed=_SAID if after_failure else ())
        left = [name for name in left if name not in case.partials]
        if left:
            found.append(f"left behind: {left}")
        if after_failure:
            case.partials = {name for name in _leftovers(case.dest) if name.endswith(".partial")}
        if case.damaged.read_bytes() != b"{}" or case.docs[0].marker not in read(case.svc, case.docs[0]):
            found.append("the live store changed")
        return found

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        return self._state(case, outcome, after_failure=True) + (
            [f"the backup raised {error!r}"] if error is not None else [])

    def after_retry(self, case: Any) -> list[str]:
        report = self.run(case)
        found = self._state(case, report, after_failure=False)
        if not report.get("ok"):
            found.append(f"the backup run again did not verify: {report.get('error') or report.get('verification')}")
        return found


# ── 6. retention pruning ──────────────────────────────────────────────────


class Retention(_ServiceOp):
    name = "retention"

    def prepare(self, base: Path) -> None:
        super().prepare(base)
        svc, tenant = self.svc, self.stores.tenant()
        make_doc(svc, tenant, "published")
        needs = make_doc(svc, tenant, "legacy_in_place")
        dest = base / "template"
        holder = Path(_perform(self.stores, svc, dest, retention=10)["path"])  # unsettled: usable
        place = svc.storage.for_space(tenant).locate_manifest(document_id=needs.doc, version_id=needs.ver)
        place.write_bytes(b"{}")
        assert read(svc, needs) == "not_ready"
        middle = _perform(self.stores, svc, dest, retention=10)
        newest = _perform(self.stores, svc, dest, retention=10)
        assert middle["ok"] and newest["ok"], (middle, newest)
        folders = [holder, Path(middle["path"]), Path(newest["path"])]
        standing = [self._standing(path) for path in folders]
        assert standing[0] in ("usable", "verified") and _holds(holder, needs), standing
        assert standing[1:] == ["verified", "verified"], standing
        self.template = SimpleNamespace(folders=folders, standing=standing, needs=needs)

    def case(self, folder: Path) -> Any:
        dest = folder / "backups"
        dest.mkdir(parents=True)
        folders = []
        for n, source in enumerate(self.template.folders):
            copy = dest / source.name
            shutil.copytree(source, copy)
            then = time.time() - (3 - n) * 3600
            os.utime(copy, (then, then))
            folders.append(copy)
        standing = dict(zip(folders, self.template.standing, strict=True))
        return _Case(svc=self.svc, docs=[self.template.needs], dest=dest, folders=folders, standing=standing)

    @staticmethod
    def _standing(folder: Path) -> str:
        from kazma_core.documents import backup

        return backup._standing_of(_verify(folder))

    def run(self, case: Any) -> Any:
        from kazma_core.documents import backup

        prefix = "document-store-" if self.stores.backend == "sqlite" else "document-pg-"
        return backup.prune_backups(case.dest, list(case.dest.glob(f"{prefix}*")), retention=1, verify=_verify,
                                    kind="matrix", prefix=prefix)

    def _state(self, case: Any) -> list[str]:
        holder, middle, newest = case.folders
        found = []
        if not holder.exists() or not _holds(holder, case.docs[0]):
            found.append("the backup holding the only parse left was removed")
        if not newest.exists():
            found.append("the newest verified backup was removed")
        for folder in _finals(case.dest):
            was = case.standing.get(folder)
            now = self._standing(folder)
            if was is None or now != was:
                found.append(f"a backup is left judged {now} (was {was}): {folder.name}")
        return found

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        return self._state(case) + ([f"pruning raised {error!r}"] if error is not None else [])

    def after_retry(self, case: Any) -> list[str]:
        self.run(case)
        found = self._state(case)
        if case.folders[1].exists():
            found.append("the superseded backup is still there after pruning again")
        if _leftovers(case.dest):
            found.append(f"left behind: {_leftovers(case.dest)}")
        return found


# ── 7. restore and its post-check ─────────────────────────────────────────


def _intact_files(root: Path) -> list[str]:
    """Each file at a final name under *root* that is not whole by the
    stored-object rule (``backup._object_damage``)."""
    from kazma_core.documents.backup import _object_damage, _sha256_file

    found = []
    for path in root.rglob("*"):
        if not path.is_file() or path.name.startswith("."):
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("data/", "documents.db")) or path.suffix not in ("", ".json") or rel.count("/") < 2:
            continue
        if _object_damage(path, rel, _sha256_file(path)) is not None:
            found.append(rel)
    return found


class Restore(_ServiceOp):
    name = "restore"

    def __init__(self, stores: Stores, *, admin_dsn: str = "") -> None:
        super().__init__(stores)
        self.admin_dsn = admin_dsn
        self.source: Any = None

    def prepare(self, base: Path) -> None:
        super().prepare(base)
        self._source(base)

    def _source(self, folder: Path) -> Any:
        """The store restored from: built once, read only by every case."""
        if self.source is None:
            svc = self.svc
            tenant = self.stores.tenant()
            docs = [make_doc(svc, tenant, "published"), make_doc(svc, tenant, "legacy_no_parse")]
            assert read(svc, docs[1]) == "not_ready"
            if self.stores.backend == "sqlite":
                from kazma_core.migration.bundle import Manifest
                from kazma_core.migration.exporter import _export_document_store

                staging = self.stores.base / "restore-bundle"
                staging.mkdir(parents=True)
                with _installed_at(svc.storage.root, ("sqlite", "sqlite")):
                    _export_document_store(staging, Manifest(), lambda _msg: None)
                source = staging
            else:
                report = _perform(self.stores, svc, self.stores.base / "restore-backups", retention=5)
                assert report["ok"], report.get("error") or report.get("verification")
                source = Path(report["path"])
            self.source = SimpleNamespace(path=source, docs=docs)
        return self.source

    def case(self, folder: Path) -> Any:
        source = self._source(folder)
        target = folder / "target"
        dsn = ""
        if self.stores.backend == "postgres":
            dsn = _new_database(self.admin_dsn, "kazma_matrix_restore")
        return _Case(svc=None, source=source, target=target, dsn=dsn, restored=False)

    def run(self, case: Any) -> Any:
        if self.stores.backend == "sqlite":
            from kazma_core.migration.importer import _restore_document_store

            report = SimpleNamespace(backup_path="", warn=lambda *_a: None, error=lambda *_a: None)
            with _installed_at(case.target, ("sqlite", "sqlite")):
                _restore_document_store(case.source.path, case.source.path / "data", report, lambda _msg: None)
            case.restored = True
            return {"ok": True}
        from kazma_core.documents import backup_pg

        report = backup_pg.restore_pg_document_backup(case.source.path, target_dsn=case.dsn, storage_root=case.target)
        case.restored = True
        return report

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        found = [f"a damaged file was left at its own name: {rel}" for rel in _intact_files(case.target)]
        if self.stores.backend == "sqlite":
            db = case.target / "documents.db"
            if db.exists():
                try:
                    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            found.append("documents.db was left damaged")
                except sqlite3.Error as exc:
                    found.append(f"documents.db was left unreadable ({exc})")
        elif error is not None and (_has_document_tables(case.dsn) or _not_empty(case.target)):
            found.append("a restore that failed left its target looking restored")
        return found

    def after_retry(self, case: Any) -> list[str]:
        if not case.restored:  # a restore that succeeded is not run into its own target again
            self.run(case)
        found = self.after_failure(case, None, None)
        if self.stores.backend == "sqlite":
            from kazma_core.documents.config import DocumentConfig
            from kazma_core.documents.ingestion import DocumentIngestionService

            svc = DocumentIngestionService(config=DocumentConfig(storage_root=case.target,
                                                                 security_malware_scan="off",
                                                                 security_local_salvage=False, ocr_enabled=False))
            try:
                published, needs = case.source.docs
                if published.marker not in read(svc, published):
                    found.append("the restored store does not read the published document")
                if read(svc, needs) != "not_ready":
                    found.append("the restored store reads a version that needs reprocessing")
            finally:
                svc.close()
        else:
            from kazma_core.documents import backup_pg
            from kazma_core.documents.backup import _inventory_of

            stored = json.loads((case.source.path / "manifest.json").read_text(encoding="utf-8"))
            mismatch = backup_pg._restored_ready_mismatch(case.dsn, case.target,
                                                          inventory=_inventory_of(stored["ready_versions"]))
            if mismatch:
                found.append(f"the restore run again does not match its backup: {mismatch}")
        return found

    def close(self, case: Any) -> None:
        if case.dsn:
            _drop_database(self.admin_dsn, case.dsn)


# ── 8. the migration export ───────────────────────────────────────────────


class Export(_ServiceOp):
    name = "export"

    def prepare(self, base: Path) -> None:
        super().prepare(base)
        svc, tenant = self.svc, self.stores.tenant()
        published = make_doc(svc, tenant, "published")
        needs = make_doc(svc, tenant, "legacy_in_place")
        place = svc.storage.for_space(tenant).locate_manifest(document_id=needs.doc, version_id=needs.ver)
        place.write_bytes(b"{}")
        assert read(svc, needs) == "not_ready"
        self.docs = [published, needs]

    def case(self, folder: Path) -> Any:
        folder.mkdir(parents=True, exist_ok=True)
        return _Case(svc=self.svc, docs=self.docs, folder=folder, runs=0)

    def run(self, case: Any) -> Any:
        from kazma_core.migration.bundle import Manifest
        from kazma_core.migration.exporter import _export_document_store

        case.runs += 1
        case.staging = case.folder / f"bundle-{case.runs}"
        case.staging.mkdir()
        shape = ("sqlite", "sqlite") if self.stores.backend == "sqlite" else ("postgres", "postgres")
        with _installed_at(case.svc.storage.root, shape):
            _export_document_store(case.staging, Manifest(), lambda _msg: None)
        return {"ok": True}

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        if error is not None:
            return []  # the export failed: no bundle is made of its staging
        tree = case.staging / "document-store"
        found = [f"the bundle holds a damaged file: {rel}" for rel in _intact_files(tree)]
        if not _holds(tree, case.docs[0]):
            found.append("the bundle lacks the published parse")
        return found

    def after_retry(self, case: Any) -> list[str]:
        self.run(case)
        return self.after_failure(case, {"ok": True}, None)


OPERATIONS: dict[str, type[_ServiceOp]] = {
    op.name: op for op in (Publication, Settlement, Upgrade, GarbageCollection, Backup, Retention, Restore, Export)
}


# ── plumbing ──────────────────────────────────────────────────────────────


@contextmanager
def _installed_at(root: Path, backends: tuple[str, str]) -> Iterator[None]:
    """The installed store's root and backends, as a CLI run reads them."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: Path(root))
        patch.setattr("kazma_core.documents.backup.installed_document_backends", lambda: backends)
        yield


def _new_database(admin_dsn: str, prefix: str) -> str:
    import psycopg

    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    return f"{admin_dsn.rpartition('/')[0]}/{name}"


def _drop_database(admin_dsn: str, dsn: str) -> None:
    import psycopg

    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{dsn.rpartition("/")[2]}" WITH (FORCE)')


def _has_document_tables(dsn: str) -> bool:
    import psycopg

    with psycopg.connect(dsn) as conn:
        return conn.execute("SELECT to_regclass('document_jobs') IS NOT NULL").fetchone()[0]


def _not_empty(root: Path) -> bool:
    return root.exists() and any(root.iterdir())


def _matrix(
    op_name: str, backend: str, base: Path, monkeypatch: Any, *, admin_dsn: str = "", control: str = "",
) -> list[points.Row]:
    stores = Stores(backend, base)
    op = OPERATIONS[op_name](stores, admin_dsn=admin_dsn) if op_name == "restore" else OPERATIONS[op_name](stores)
    only = None
    if control:
        only = _plant(control, monkeypatch)
    with points.installed(monkeypatch):
        return points.run_matrix(op, base, backend=backend, only=only)


def _plant(control: str, monkeypatch: Any) -> Callable[[points.Key], bool]:
    """A regression an earlier round fixed, put back for a negative control,
    and the steps the control narrows the matrix to."""
    from kazma_core.documents import backup, storage

    if control == "deletion_in_place":
        # Before this round: a pruned backup removed where it stood.
        def in_place(folder: Path) -> bool:
            try:
                shutil.rmtree(folder)
                return True
            except OSError:
                return False

        monkeypatch.setattr(backup, "_delete_backup", in_place)
        return lambda key: key[1] in ("os.unlink", "os.rmdir") and "documents/backup.py" in key[2]
    if control == "evidence_consumed":
        # Round eight: the staged parse removed with the move, before the
        # guard's transaction commits the record (recheck 8, R8-3).
        real = storage.SpaceStorage.publish_staged_manifest

        def consumes(self, *, document_id, version_id, job_id, publication):
            done = real(self, document_id=document_id, version_id=version_id, job_id=job_id,
                        publication=publication)
            for job, n, path in self.staged_manifests(document_id=document_id, version_id=version_id):
                if done and job == str(job_id) and n == publication.attempt:
                    path.unlink()
            return done

        monkeypatch.setattr(storage.SpaceStorage, "publish_staged_manifest", consumes)
        return lambda key: key[0] == "commit" and "documents/jobs_pg.py" in key[2]
    if control == "copy_in_place":
        # Before this round: a copy written straight to its own name (here
        # cut short half way, at a sync between its halves), and an import
        # that skips a file already there when it is run again.
        def in_place(src, dst, rel, **_kwargs):
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = Path(src).read_bytes()
            with open(dst, "wb") as writer:
                writer.write(data[: len(data) // 2])
                writer.flush()
                os.fsync(writer.fileno())
                writer.write(data[len(data) // 2:])
            digest = hashlib.sha256(data).hexdigest()
            return digest, backup._object_damage(Path(dst), rel, digest) is None

        monkeypatch.setattr(backup, "copy_object", in_place)
        return lambda key: key[1] == "os.fsync" and "migration/importer.py" in key[2]
    if control == "no_undo":
        # Before this round: a failed restore left what it had put back.
        monkeypatch.setattr("kazma_core.documents.backup_pg._undo_restore", lambda *_a, **_k: None)
        return lambda key: key[0] == "process" or (key[1] == "open" and "backup_pg.py" in key[2])
    raise ValueError(control)


def _report(rows: list[points.Row], record_property: Any) -> None:
    text = points.table(rows)
    print(f"\n{text}")
    record_property("matrix", text)
    failed = [row for row in rows if not row.ok]
    reached = sum(1 for row in rows if row.fired)
    assert rows and reached >= len(rows) // 2, f"most failures were never reached:\n{text}"
    assert not failed, "\n" + points.table(failed)


# ── the tests ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("op_name", list(OPERATIONS))
def test_every_step_of_an_operation_failed_in_turn_on_sqlite(op_name, tmp_path, monkeypatch, record_property):
    monkeypatch.setenv("KAZMA_DOCUMENTS_METADATA_BACKEND", "sqlite")
    monkeypatch.setenv("KAZMA_DOCUMENTS_JOBS_BACKEND", "sqlite")
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: None)
    with tests_own():
        rows = _matrix(op_name, "sqlite", tmp_path, monkeypatch)
    _report(rows, record_property)


def _child(op_name: str, dsn: str, base: str, admin_dsn: str, queue: Any, control: str = "") -> None:
    try:
        from tests._pg_child import use_database

        use_database(dsn)
        _arm_if_asked(dsn)
        patch = pytest.MonkeyPatch()
        patch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: None)
        root = Path(base) / "shared-store"
        patch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: root)
        try:
            with tests_own():
                rows = _matrix(op_name, "postgres", Path(base), patch, admin_dsn=admin_dsn, control=control)
        finally:
            patch.undo()
        queue.put(("ok", [row.__dict__ for row in rows]))
    except BaseException:  # noqa: BLE001 - reported to the parent
        queue.put(("error", traceback.format_exc()))


def _arm_if_asked(dsn: str) -> None:
    """The second lock armed in the child's own database, as the session
    plugin arms the shared one (``tests/_second_lock_armed.py``)."""
    if (os.environ.get("KAZMA_TEST_SECOND_LOCK") or "").strip().lower() != "armed":
        return
    from kazma_core.db import row_security

    from tests._second_lock_armed import _in_place_and_armed
    from tests.test_pg_app_role import _every_store_set_up

    _every_store_set_up(dsn)
    _in_place_and_armed(dsn)
    assert row_security.armed()


@pytest.fixture
def private_database():
    psycopg = pytest.importorskip("psycopg")
    base = os.environ.get("KAZMA_DATABASE_URL", "")
    if not base or os.environ.get("KAZMA_TEST_ALLOW_REAL_DB") != "1":
        pytest.skip("Postgres not configured")
    from kazma_core.migration.pg_bridge import PgToolNotFound, resolve_pg_dump, resolve_pg_restore

    try:
        resolve_pg_dump()
        resolve_pg_restore()
    except PgToolNotFound:
        pytest.skip("pg_dump/pg_restore not available")
    dsn = _new_database(base, "kazma_matrix")
    try:
        yield base, dsn
    finally:
        _drop_database(base, dsn)
        del psycopg


def _in_a_child(op_name: str, tmp_path: Path, private_database: tuple[str, str], control: str = "") -> list:
    admin, dsn = private_database
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    child = ctx.Process(target=_child, args=(op_name, dsn, str(tmp_path), admin, queue, control))
    child.start()
    try:
        status, value = queue.get(timeout=1500)
    finally:
        child.join(60)
        if child.is_alive():
            child.kill()
            child.join(10)
    assert status == "ok", value
    return [points.Row(**row) for row in value]


@pytest.mark.postgres
@pytest.mark.parametrize("op_name", list(OPERATIONS))
def test_every_step_of_an_operation_failed_in_turn_on_postgres(op_name, tmp_path, private_database, record_property):
    _report(_in_a_child(op_name, tmp_path, private_database), record_property)


# ── negative controls: a regression put back, and the matrix finds it ────


def _found(rows: list[points.Row], words: str) -> bool:
    return any(words in problem for row in rows for problem in row.problems)


def test_control_the_matrix_finds_a_pruned_backup_removed_where_it_stood(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DOCUMENTS_METADATA_BACKEND", "sqlite")
    monkeypatch.setenv("KAZMA_DOCUMENTS_JOBS_BACKEND", "sqlite")
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: None)
    with tests_own():
        rows = _matrix("retention", "sqlite", tmp_path, monkeypatch, control="deletion_in_place")
    assert _found(rows, "a backup is left judged"), points.table(rows)


def test_control_the_matrix_finds_a_copy_cut_short_at_its_own_name(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DOCUMENTS_METADATA_BACKEND", "sqlite")
    monkeypatch.setenv("KAZMA_DOCUMENTS_JOBS_BACKEND", "sqlite")
    with tests_own():
        rows = _matrix("restore", "sqlite", tmp_path, monkeypatch, control="copy_in_place")
    assert _found(rows, "a damaged file was left at its own name"), points.table(rows)


@pytest.mark.postgres
def test_control_the_matrix_finds_a_failed_restore_left_in_place(tmp_path, private_database):
    rows = _in_a_child("restore", tmp_path, private_database, control="no_undo")
    assert _found(rows, "left its target looking restored"), points.table(rows)


@pytest.mark.postgres
def test_control_the_matrix_finds_a_publication_that_consumes_its_evidence(tmp_path, private_database):
    rows = _in_a_child("publication", tmp_path, private_database, control="evidence_consumed")
    assert _found(rows, "its staged evidence is gone"), points.table(rows)
