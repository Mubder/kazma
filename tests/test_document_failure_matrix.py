"""Every step of every multi-step documents operation, failed in turn.

Eight outside rechecks of the documents audit each closed its findings and
turned up new ones, almost all where a step failed part way: a rollback
after a file moved (R8-3), a second read that failed (R8-1), a copy that
could not be removed (R8-4), a listing that failed (recheck 6, B3). This is
the class gate: one parametrised test per operation the audit rounds added
or changed and per half of its step families, run on SQLite and on
Postgres, failing each step of it in turn (``tests/_document_failure_points.py``:
file calls, streams after their open, listings part way, statements,
commits, rollbacks, SQLite's online backup, Postgres sign-ins, real
connection loss, and processes that do not start, end nonzero, time out
or stop part way) -- every occurrence of a repeated step, or a bounded
sample with the middle ones; the undo and recovery steps found only after
an error too -- and holding the store, as the failure left it, to four
invariants:

1. no unproven parse becomes readable -- a read answers the verified text or
   an error, a version is recorded only from its evidence, and no fault
   settles a provable version as needing reprocessing;
2. the last good backup and the last readable parse survive: a backup
   verifies after every cell, and every surviving prior copy holds what it
   held;
3. nothing half-written is left as if complete -- no file at a reader's name
   that is not whole, no backup folder judged other than it was or neither
   verified nor said failed, no partial folder left behind, and every
   original and parse of the source in what an export or a restore made
   (the bundle imports and reads; every document table is checked);
4. the operation run again, with no failure, succeeds.

The operations: publication and its guard (a publication a crash cut short,
an older build's staged parse), settlement and ``unresolved_reason``, the
legacy upgrade and its cursor, garbage collection's decisions, backup build
and verify, retention pruning (with real and unrelated leftovers beside
it), restore and its post-check (into an absent, an empty and an occupied
root, and replacing tables), and the migration export.

Recheck 9 (R9-Q1): every planned fault must fire -- a cell whose fault
never fired fails the test, and no share of them is allowed -- and every
family the operation is declared to use (:data:`EXPECTED`) must get at least
one real injection; baseline, injected and unreachable cells are counted
apart (``SUMMARY``, the ``matrix_counts`` property). One fault-then-restart
sequence per operation with durable state kills the run in a child process
at its middle durable step and runs it again as a new start.

SQLite runs here; Postgres runs each operation in a child process on a
private database of the server ``KAZMA_DATABASE_URL`` names
(``KAZMA_TEST_ALLOW_REAL_DB=1``), the catalog and the queue both there, the
second lock armed in it when ``KAZMA_TEST_SECOND_LOCK=armed``. The matrix is
printed (``-s``) and kept as the test's ``matrix`` property.

Negative controls (``test_control_*``): a regression an earlier round left
is put back and the matrix, narrowed to the steps that reach it, finds it --
a pruned backup removed where it stood, a sweep that removes what is not
Kazma's, a copy cut short at its own name (by the real stream, inside the
copy's loop), a failed Postgres restore left in its target, and round
eight's publication that removed its staged evidence before the guard's
commit (R8-3). An undo that takes what it did not make is
``tests/test_document_restore_owns_its_target.py``'s. Each check recheck 9
added has a control that plants the state it looks for (Astra's three
``test_gate.py`` cases among them), and a toy operation shows the harness
fails every occurrence and the undo path.
"""

from __future__ import annotations

import hashlib
import io
import json
import multiprocessing
import os
import shutil
import sqlite3
import tempfile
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


class ProcessDied(Exception):
    """What a restart sequence's checks are told of the run that died: it
    neither returned nor raised (``os._exit`` at its fault)."""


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


def _leftovers(dest: Path, *, allowed: tuple[str, ...] = (), unrelated: frozenset[str] = frozenset()) -> list[str]:
    """What is beside the backups that is not one: a partial run, a pruned
    folder whose removal was cut short. Neither is named as a backup (none
    is judged as one); *allowed* names the suffixes a failure may leave,
    *unrelated* the folders that are not Kazma's."""
    if not dest.is_dir():
        return []
    return sorted(p.name for p in dest.iterdir()
                  if p.name.startswith(".") and not p.name.endswith(allowed) and p.name not in unrelated)


#: What a failure may leave beside the backups, said in the log: a partial
#: run whose folder could not be removed (swept once its run is gone and a
#: day old), a pruned folder whose removal was cut short (swept at the next run).
_SAID = (".partial", ".deleting")


def _tree(folder: Path) -> dict[str, str]:
    """Every file under *folder* and its digest: what a copy held."""
    if not folder.is_dir():
        return {}
    return {p.relative_to(folder).as_posix(): _sha(p.read_bytes()) for p in folder.rglob("*") if p.is_file()}


def _perform(stores: Stores, svc, dest: Path, retention: int) -> dict:
    from kazma_core.documents import backup

    if stores.backend == "sqlite":
        return backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=retention)
    return backup.perform_document_backup(dest_dir=dest, retention=retention)


def _holds(folder: Path, d: Doc) -> bool:
    return any(path.is_file() and path.read_bytes() == d.verified
               for path in folder.rglob(f"{d.ver}.json"))


def _recorded_failure(folder: Path) -> bool:
    """Whether a backup folder says it is not verified (its manifest's
    verification): a failed run's final folder classified as failed."""
    try:
        stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    verification = stored.get("verification") if isinstance(stored, dict) else None
    return isinstance(verification, dict) and verification.get("ok") is False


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
        return _Case(svc=self.svc, docs=self.template.docs, dest=dest, good=good, good_tree=_tree(good),
                     damaged=self.template.damaged, partials=set())

    def run(self, case: Any) -> Any:
        return _perform(self.stores, case.svc, case.dest, retention=1)

    def _state(self, case: Any, outcome: Any, *, after_failure: bool) -> list[str]:
        found = []
        finals = _finals(case.dest)
        verified = [f for f in finals if _verify(f)["ok"]]
        # Recheck 9, R9-Q1: at least one backup verifies NOW, after every
        # cell -- the last good one, unchanged, or a newer one.
        if not verified:
            found.append("no backup verifies now: the last good one was lost or damaged")
        if case.good.exists() and _tree(case.good) != case.good_tree:
            found.append("the last good backup's files changed")
        for folder in verified:
            if not _holds(folder, case.docs[0]):
                found.append(f"a backup verified without the published parse: {folder.name}")
        for folder in finals:
            if folder not in verified and folder != case.good and not _recorded_failure(folder):
                found.append(f"a backup folder neither verifies nor says it failed: {folder.name}")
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
        raised = error is not None and not isinstance(error, ProcessDied)
        return self._state(case, outcome, after_failure=True) + ([f"the backup raised {error!r}"] if raised else [])

    def after_retry(self, case: Any) -> list[str]:
        report = self.run(case)
        with points.checking():
            found = self._state(case, report, after_failure=False)
            if not report.get("ok"):
                found.append(f"the backup run again did not verify: {report.get('error') or report.get('verification')}")
            elif _finals(case.dest)[-1] != Path(report["path"]) or not _verify(Path(report["path"]))["ok"]:
                found.append("the backup run again is not the newest freshly verified one")
        return found


# ── 6. retention pruning ──────────────────────────────────────────────────


def _dead_writer() -> dict:
    """A backup writer's mark (``migration.bundle``'s) naming a process of
    this host that is not running: a run that died."""
    import socket

    import psutil

    pid = max(psutil.pids()) + 7919
    while psutil.pid_exists(pid):
        pid += 7919
    return {"host": socket.gethostname(), "pid": pid, "started": "1700000000.000"}


class Retention(_ServiceOp):
    name = "retention"

    def prepare(self, base: Path) -> None:
        from kazma_core.documents import backup
        from kazma_core.migration.bundle import IN_USE_MARKER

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
        # Beside them, what earlier runs left (seeded before discovery,
        # recheck 9): a pruned backup whose removal was cut short, with its
        # deletion record, and the partial folder of a run that died ...
        prefix = self.prefix
        doomed = dest / f"{prefix}1700000000-0123456789ab"
        shutil.copytree(folders[2], doomed)
        real = backup.shutil.rmtree
        try:
            backup.shutil.rmtree = lambda *_a, **_k: (_ for _ in ()).throw(OSError("cut short"))
            assert backup._delete_backup(doomed)
        finally:
            backup.shutil.rmtree = real
        dead = dest / f".{prefix}1700000001-abcdefabcdef.partial"
        dead.mkdir()
        (dead / "documents.db").write_bytes(b"half")
        (dead / IN_USE_MARKER).write_text(json.dumps(_dead_writer()), encoding="utf-8")
        # ... and what is not Kazma's, named like a leftover.
        own = dest / f".{prefix}manual-recovery.partial"
        shutil.copytree(holder, own)
        (dest / f".{prefix}notes.deleting").mkdir()
        (dest / f".{prefix}notes.deleting" / "notes.txt").write_text("an operator's", encoding="utf-8")
        self.template = SimpleNamespace(
            folders=folders, standing=standing, needs=needs,
            leftovers=[f".{doomed.name}.deleting", dead.name],
            unrelated=[own.name, f".{prefix}notes.deleting"])

    @property
    def prefix(self) -> str:
        return "document-store-" if self.stores.backend == "sqlite" else "document-pg-"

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
        for name in [*self.template.leftovers, *self.template.unrelated]:
            shutil.copytree(self.template.folders[0].parent / name, dest / name)
            _age_tree(dest / name, days=2)
        standing = dict(zip(folders, self.template.standing, strict=True))
        trees = {path: _tree(path) for path in [*folders, *(dest / n for n in self.template.unrelated)]}
        return _Case(svc=self.svc, docs=[self.template.needs], dest=dest, folders=folders, standing=standing,
                     trees=trees, unrelated=frozenset(self.template.unrelated), deleted=None)

    @staticmethod
    def _standing(folder: Path) -> str:
        from kazma_core.documents import backup

        return backup._standing_of(_verify(folder))

    def run(self, case: Any) -> Any:
        from kazma_core.documents import backup

        return backup.prune_backups(case.dest, list(case.dest.glob(f"{self.prefix}*")), retention=1, verify=_verify,
                                    kind="matrix", prefix=self.prefix)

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
        # Recheck 9: every surviving prior copy, and every folder that is
        # not Kazma's, holds what it held.
        for path, tree in case.trees.items():
            if path.exists() and _tree(path) != tree:
                found.append(f"a folder kept changed: {path.name}")
            elif not path.exists() and path.name in case.unrelated:
                found.append(f"the sweep removed a folder Kazma did not make: {path.name}")
        return found

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        raised = error is not None and not isinstance(error, ProcessDied)
        return self._state(case) + ([f"pruning raised {error!r}"] if raised else [])

    def after_retry(self, case: Any) -> list[str]:
        had_middle = case.folders[1].exists()
        ALERTS.clear()
        deleted = self.run(case)
        with points.checking():
            found = self._state(case)
            if case.folders[1].exists():
                found.append("the superseded backup is still there after pruning again")
            if deleted != (1 if had_middle else 0):
                found.append(f"pruning again said it deleted {deleted} backup(s), not {int(had_middle)}")
            left = _leftovers(case.dest, unrelated=case.unrelated)
            if left:
                found.append(f"left behind: {left}")
            if ALERTS:
                found.append(f"pruning again raised alerts: {ALERTS}")
        return found


def _age_tree(root: Path, days: float = 3) -> None:
    then = time.time() - days * 86400
    for path in [root, *root.rglob("*")]:
        os.utime(path, (then, then))


# ── 7. restore and its post-check ─────────────────────────────────────────


def _intact_files(root: Path) -> list[str]:
    """Each file at a final name under *root* that is not whole by the
    stored-object rule (``backup._object_damage``)."""
    from kazma_core.documents.backup import _object_damage, _sha256_file

    found = []
    if not root.is_dir():
        return found
    for path in root.rglob("*"):
        if not path.is_file() or any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("data/", "documents.db")) or path.suffix not in ("", ".json") or rel.count("/") < 2:
            continue
        if _object_damage(path, rel, _sha256_file(path)) is not None:
            found.append(rel)
    return found


def _store_inventory(svc, docs: list[Doc]) -> dict[str, bytes]:
    """Every original the catalog holds for *docs* and each readable parse,
    where the live store keeps it (``rel -> bytes``): what an export, a
    backup's restore and an import must all carry -- read from the store,
    never from the code under test."""
    from kazma_core.documents.storage import blob_rels, first_present, manifest_rels

    root = Path(svc.storage.root)
    found: dict[str, bytes] = {}
    for d in docs:
        rel = first_present(root, blob_rels(d.tenant, "originals", _sha(d.marker.encode("utf-8"))))
        found[rel] = (root / rel).read_bytes()
        if d.shape == "published":
            rel = first_present(root, manifest_rels(d.tenant, d.doc, d.ver))
            found[rel] = (root / rel).read_bytes()
    return found


def _missing(tree: Path, inventory: dict[str, bytes]) -> list[str]:
    found = []
    for rel, data in sorted(inventory.items()):
        path = tree / rel
        if not path.is_file():
            found.append(f"lacks {rel}")
        elif path.read_bytes() != data:
            found.append(f"holds other bytes at {rel}")
    return found


class Restore(_ServiceOp):
    """A restore. The target before it: ``absent`` (the storage root is not
    there), ``empty`` (there and empty), ``occupied`` (another store's file
    in it: refused, changing nothing), ``replace`` (Postgres: the database
    holds older document tables, replaced)."""

    name = "restore"
    target = "absent"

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
            inventory = _store_inventory(svc, docs)
            if self.stores.backend == "sqlite":
                from kazma_core.migration.bundle import Manifest
                from kazma_core.migration.exporter import _export_document_store

                staging = self.stores.base / f"{self.name}-bundle"
                staging.mkdir(parents=True)
                with _installed_at(svc.storage.root, ("sqlite", "sqlite")):
                    _export_document_store(staging, Manifest(), lambda _msg: None)
                source = staging
            else:
                report = _perform(self.stores, svc, self.stores.base / f"{self.name}-backups", retention=5)
                assert report["ok"], report.get("error") or report.get("verification")
                source = Path(report["path"])
            self.source = SimpleNamespace(path=source, docs=docs, inventory=inventory, tree=_tree(source))
        return self.source

    def case(self, folder: Path) -> Any:
        source = self._source(folder)
        target = folder / "target"
        theirs: dict[str, str] = {}
        if self.target in ("empty", "occupied"):
            target.mkdir(parents=True)
        if self.target == "occupied":
            (target / "another-store.bin").write_bytes(b"another store's file")
            theirs = _tree(target)
        dsn = ""
        older: dict[str, int] = {}
        if self.stores.backend == "postgres":
            dsn = _new_database(self.admin_dsn, "kazma_matrix_restore", template=self._older_template())
            if self.target == "replace":
                older = _document_tables(dsn)
        return _Case(svc=None, source=source, target=target, dsn=dsn, restored=False, theirs=theirs, older=older)

    def run(self, case: Any) -> Any:
        if self.stores.backend == "sqlite":
            from kazma_core.migration.importer import _restore_document_store

            report = SimpleNamespace(backup_path="", warn=lambda *_a: None, error=lambda *_a: None)
            with _installed_at(case.target, ("sqlite", "sqlite")):
                _restore_document_store(case.source.path, case.source.path / "data", report, lambda _msg: None)
            case.restored = True
            return {"ok": True}
        from kazma_core.documents import backup_pg

        try:
            report = backup_pg.restore_pg_document_backup(case.source.path, target_dsn=case.dsn,
                                                          storage_root=case.target,
                                                          replace_document_tables=self.target == "replace")
        except RuntimeError as exc:
            if self.target == "occupied" and "not empty" in str(exc):
                return {"ok": False, "refused": str(exc)}  # what this operation is: a refusal
            raise
        case.restored = True
        return report

    def _older_template(self) -> str:
        """For a replacing restore: a database holding the older document
        tables, as the whole-database restore leaves them (``pg_shared``),
        made once; each case's database is a copy of it."""
        if self.target != "replace":
            return ""
        if not getattr(self, "older_dsn", ""):
            from kazma_core.migration.pg_bridge import restore_database

            self.older_dsn = _new_database(self.admin_dsn, "kazma_matrix_older")
            restore_database(self.source.path / "documents.pgdump", self.older_dsn)
        return self.older_dsn.rpartition("/")[2]

    def finish(self) -> None:
        super().finish()
        if getattr(self, "older_dsn", ""):
            _drop_database(self.admin_dsn, self.older_dsn)

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        found = [f"a damaged file was left at its own name: {rel}" for rel in _intact_files(case.target)]
        if _tree(case.source.path) != case.source.tree:
            found.append("the backup restored from changed")
        if self.target == "occupied":
            return found + self._refused(case, outcome, error)
        if self.stores.backend == "sqlite":
            db = case.target / "documents.db"
            if db.exists():
                try:
                    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            found.append("documents.db was left damaged")
                except sqlite3.Error as exc:
                    found.append(f"documents.db was left unreadable ({exc})")
        elif error is not None:
            from kazma_core.documents import backup_pg

            if not backup_pg._root_journal(case.target).exists():
                # Said undone: every document table (recheck 9, not only the
                # jobs) and every file it made is gone; a root that was there stays.
                # The older tables a replacing restore was given stay until
                # it drops them (by identity); any other is the restore's.
                tables = sorted(name for name, oid in _document_tables(case.dsn).items()
                                if getattr(case, "older", {}).get(name) != oid)
                if tables:
                    found.append(f"a restore that failed left document tables: {tables}")
                if _not_empty(case.target):
                    found.append("a restore that failed left files in its target")
                if self.target == "empty" and not case.target.is_dir():
                    found.append("a failed restore removed a storage root it did not make")
        if error is None and isinstance(outcome, dict) and outcome.get("ok"):
            found += self._complete(case)
        return found

    def _refused(self, case: Any, outcome: Any, error: Any) -> list[str]:
        found = []
        if error is None and not (isinstance(outcome, dict) and outcome.get("refused")):
            found.append(f"a restore into an occupied target did not refuse: {outcome}")
        if _tree(case.target) != case.theirs:
            found.append("a refused restore changed the occupied target")
        if case.dsn and _document_tables(case.dsn):
            found.append("a refused restore left document tables")
        return found

    def _complete(self, case: Any) -> list[str]:
        """Every original and parse of the source store is in the target, whole."""
        found = [f"the restored store {gap}" for gap in _missing(case.target, case.source.inventory)]
        if self.stores.backend == "sqlite":
            return found
        from kazma_core.documents import backup_pg
        from kazma_core.documents.backup import _inventory_of

        stored = json.loads((case.source.path / "manifest.json").read_text(encoding="utf-8"))
        tables = sorted(_document_tables(case.dsn))
        if tables != sorted(stored["table_counts"]):
            found.append(f"the restored database holds {tables}, not the backup's tables")
        mismatch = backup_pg._restored_ready_mismatch(case.dsn, case.target,
                                                      inventory=_inventory_of(stored["ready_versions"]))
        if mismatch:
            found.append(f"the restore does not match its backup: {mismatch}")
        journal = backup_pg._root_journal(case.target)
        if journal.exists() and json.loads(journal.read_text(encoding="utf-8")).get("phase") != "done":
            # One that says "done" is said in the log and undoes nothing: the
            # next restore of the root removes it.
            found.append("a finished restore left a journal of an unfinished one")
        if any(p.name.startswith(".kazma-restore-") for p in case.target.iterdir()):
            found.append("a finished restore left its own folder in the root")
        return found

    def after_retry(self, case: Any) -> list[str]:
        if self.target == "occupied":
            outcome = self.run(case)  # refused again, changing nothing
            with points.checking():
                return self._refused(case, outcome, None)
        found: list[str] = []
        if not case.restored:  # a restore that succeeded is not run into its own target again
            found += self._run_again(case)
        with points.checking():
            found += self.after_failure(case, None, None) + self._complete(case)
            if self.stores.backend == "sqlite":
                from kazma_core.documents.config import DocumentConfig
                from kazma_core.documents.ingestion import DocumentIngestionService

                svc = DocumentIngestionService(config=DocumentConfig(storage_root=case.target,
                                                                     security_malware_scan="off",
                                                                     security_local_salvage=False,
                                                                     ocr_enabled=False))
                try:
                    published, needs = case.source.docs
                    if published.marker not in read(svc, published):
                        found.append("the restored store does not read the published document")
                    if read(svc, needs) != "not_ready":
                        found.append("the restored store reads a version that needs reprocessing")
                finally:
                    svc.close()
        return found

    def _run_again(self, case: Any) -> list[str]:
        """The restore again. One refusal is a declared outcome, not a
        failure (recheck 10, R10-2): a dead or failed run's restore committed
        and its tables' identities were never read, so no restore may take
        them for its own. That refusal must keep those tables as they are
        and say each one; the operator's step it names (dropping them) is
        taken, and the restore run again must then succeed."""
        if not case.dsn:
            self.run(case)
            return []
        with points.checking():
            before = _document_tables(case.dsn)
        try:
            self.run(case)
            return []
        except RuntimeError as exc:
            if "identities were never recorded" not in str(exc):
                raise
            refusal = str(exc)
        found: list[str] = []
        with points.checking():
            after = _document_tables(case.dsn)
            if after != before:
                found.append(f"the refusal changed the document tables ({before} -> {after})")
            unproven = sorted(name for name, oid in after.items() if getattr(case, "older", {}).get(name) != oid)
            if not unproven or any(name not in refusal for name in unproven):
                found.append(f"the refusal did not name every table it kept ({unproven}): {refusal}")
            if "by hand" not in refusal:
                found.append(f"the refusal did not say the step that recovers: {refusal}")
            from kazma_core.documents import backup_pg

            if not backup_pg._root_journal(case.target).exists():
                found.append("the refusal removed the journal that records the unfinished restore")
            psycopg = pytest.importorskip("psycopg")
            sql = psycopg.sql

            with psycopg.connect(case.dsn, autocommit=True) as conn:  # the operator's step
                conn.execute(sql.SQL("DROP TABLE {}").format(sql.SQL(", ").join(map(sql.Identifier, unproven))))
        self.run(case)
        return found

    def close(self, case: Any) -> None:
        if case.dsn:
            _drop_database(self.admin_dsn, case.dsn)


class RestoreIntoEmpty(Restore):
    name = "restore_empty"
    target = "empty"


class RestoreIntoOccupied(Restore):
    name = "restore_occupied"
    target = "occupied"


class RestoreReplacing(Restore):
    name = "restore_replace"
    target = "replace"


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
        # Read from the live store, never from an export (recheck 9, R9-Q1).
        self.inventory = _store_inventory(svc, self.docs)
        self.documents = self._documents(Path(svc.storage.root) / "documents.db")

    @staticmethod
    def _documents(db: Path) -> int | None:
        if not db.is_file():
            return None
        with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])

    def case(self, folder: Path) -> Any:
        folder.mkdir(parents=True, exist_ok=True)
        return _Case(svc=self.svc, docs=self.docs, folder=folder, runs=0, staging=folder / "bundle-0")

    def run(self, case: Any) -> Any:
        from kazma_core.migration.bundle import Manifest
        from kazma_core.migration.exporter import _export_document_store

        case.runs += 1
        while (case.folder / f"bundle-{case.runs}").exists():  # a run that died made one
            case.runs += 1
        case.staging = case.folder / f"bundle-{case.runs}"
        case.staging.mkdir()
        shape = ("sqlite", "sqlite") if self.stores.backend == "sqlite" else ("postgres", "postgres")
        with _installed_at(case.svc.storage.root, shape):
            _export_document_store(case.staging, Manifest(), lambda _msg: None)
        return {"ok": True}

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        if error is not None:
            # The export failed: no bundle is made of its staging, and nothing
            # in any staging stands whole at its name that is not.
            return [f"a bundle holds a damaged file: {rel}"
                    for staging in sorted(case.folder.glob("bundle-*"))
                    for rel in _intact_files(staging / "document-store")]
        tree = case.staging / "document-store"
        found = [f"the bundle holds a damaged file: {rel}" for rel in _intact_files(tree)]
        return found + self._whole(case)

    def _whole(self, case: Any) -> list[str]:
        """Every original and parse of the source store is in the bundle, its
        catalog opens and counts the store's documents, and the bundle
        imports into a store that reads them (recheck 9, R9-Q1)."""
        tree = case.staging / "document-store"
        found = [f"the bundle {gap}" for gap in _missing(tree, self.inventory)]
        if self.stores.backend == "sqlite":
            db = case.staging / "data" / "documents.db"
            try:
                if self._documents(db) != self.documents:
                    found.append("the bundle's catalog does not hold the store's documents")
                with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
                    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        found.append("the bundle's catalog is damaged")
            except sqlite3.Error as exc:
                found.append(f"the bundle's catalog cannot be read ({exc})")
        return found + self._round_trip(case)

    def _round_trip(self, case: Any) -> list[str]:
        from kazma_core.migration.importer import _restore_document_store

        target = case.folder / f"imported-{case.runs}"
        report = SimpleNamespace(backup_path="", warn=lambda *_a: None, error=lambda *_a: None)
        shape = ("sqlite", "sqlite") if self.stores.backend == "sqlite" else ("postgres", "postgres")
        try:
            with _installed_at(target, shape):
                _restore_document_store(case.staging, case.staging / "data", report, lambda _msg: None)
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            return [f"the bundle does not import ({type(exc).__name__}: {exc})"]
        found = [f"the imported bundle {gap}" for gap in _missing(target, self.inventory)]
        if self.stores.backend == "sqlite":
            from kazma_core.documents.config import DocumentConfig
            from kazma_core.documents.ingestion import DocumentIngestionService

            svc = DocumentIngestionService(config=DocumentConfig(storage_root=target, security_malware_scan="off",
                                                                 security_local_salvage=False, ocr_enabled=False))
            try:
                published, needs = self.docs
                if published.marker not in read(svc, published):
                    found.append("the imported bundle does not read the published document")
                if read(svc, needs) != "not_ready":
                    found.append("the imported bundle reads a version that needs reprocessing")
            finally:
                svc.close()
        return found

    def after_retry(self, case: Any) -> list[str]:
        self.run(case)
        with points.checking():
            return self.after_failure(case, {"ok": True}, None)


OPERATIONS: dict[str, type[_ServiceOp]] = {
    op.name: op for op in (Publication, Settlement, Upgrade, GarbageCollection, Backup, Retention, Restore,
                           RestoreIntoEmpty, RestoreIntoOccupied, RestoreReplacing, Export)
}
#: The restore into an occupied root and the one replacing tables are
#: Postgres's: a SQLite import merges into its install by design.
POSTGRES_ONLY = frozenset({"restore_occupied", "restore_replace"})
#: The steps a matrix fails first, in four shares a test each (each well
#: inside the 300 s a test may take): file steps that look (and listings
#: part way), file steps that change something, streams after their open,
#: and the databases' and processes'. The undo and recovery steps a fault
#: leads to are failed whatever their share.
_DATA = frozenset({"statement", "commit", "rollback", "backup", "connect", "process"})
GROUPS: dict[str, Callable[[points.Key], bool]] = {
    "looks": lambda key: (key[0] == "file" and key[1] in points._LOOKS) or key[0] == "iterator",
    "changes": lambda key: key[0] == "file" and key[1] not in points._LOOKS,
    "streams": lambda key: key[0] == "stream",
    "data": lambda key: key[0] in _DATA,
}
GROUP_FAMILIES: dict[str, frozenset[str]] = {
    "looks": frozenset({"file", "iterator"}), "changes": frozenset({"file"}), "streams": frozenset({"stream"}),
    "data": _DATA,
}
#: Each family of step an operation is declared to reach, by backend: each
#: must get at least one real injection in its share (recheck 9, R9-Q1:
#: "every planned fault fired" proves nothing of a family discovery never
#: found -- a hook that stopped counting would pass). A change that makes
#: an operation stop or start using a family changes this table.
_F, _I, _S = "file", "iterator", "stream"
EXPECTED: dict[tuple[str, str], frozenset[str]] = {
    ("publication", "sqlite"): frozenset({_F, _I, _S, "statement"}),
    ("settlement", "sqlite"): frozenset({_F, _I, _S, "statement"}),
    ("upgrade", "sqlite"): frozenset({_F, _I, _S, "statement"}),
    ("gc", "sqlite"): frozenset({_F, _I, "statement", "commit"}),
    ("backup", "sqlite"): frozenset({_F, _I, _S, "statement", "commit", "backup"}),
    ("retention", "sqlite"): frozenset({_F, _I, _S, "statement"}),
    ("restore", "sqlite"): frozenset({_F, _I, _S, "backup"}),
    ("restore_empty", "sqlite"): frozenset({_F, _I, _S, "backup"}),
    ("export", "sqlite"): frozenset({_F, _S, "statement", "backup"}),
    ("publication", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect"}),
    ("settlement", "postgres"): frozenset({_F, _I, _S, "statement", "connect"}),
    ("upgrade", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect"}),
    ("gc", "postgres"): frozenset({_F, _I, "statement", "commit", "connect"}),
    ("backup", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect", "process"}),
    ("retention", "postgres"): frozenset({_F, _I, _S}),
    ("restore", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect", "process"}),
    ("restore_empty", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect", "process"}),
    ("restore_occupied", "postgres"): frozenset({_F, _I, _S, "statement", "connect"}),
    ("restore_replace", "postgres"): frozenset({_F, _I, _S, "statement", "commit", "connect", "process"}),
    ("export", "postgres"): frozenset({_F, _S, "statement", "connect"}),
}

#: Alerts raised while a matrix runs (``ops_alerts.alert``, recorded).
ALERTS: list[tuple] = []


def _record_alert(*args: Any, **kwargs: Any) -> None:
    ALERTS.append(args[:2])


# ── plumbing ──────────────────────────────────────────────────────────────


@contextmanager
def _installed_at(root: Path, backends: tuple[str, str]) -> Iterator[None]:
    """The installed store's root and backends, as a CLI run reads them."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: Path(root))
        patch.setattr("kazma_core.documents.backup.installed_document_backends", lambda: backends)
        yield


def _new_database(admin_dsn: str, prefix: str, *, template: str = "") -> str:
    import secrets

    psycopg = pytest.importorskip("psycopg")

    # Never from uuid4: a cell's ids are made in order (points.same_ids),
    # and a database's name is the whole server's.
    name = f"{prefix}_{secrets.token_hex(5)}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else ""))
    return f"{admin_dsn.rpartition('/')[0]}/{name}"


def _drop_database(admin_dsn: str, dsn: str) -> None:
    psycopg = pytest.importorskip("psycopg")

    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{dsn.rpartition("/")[2]}" WITH (FORCE)')


def _document_tables(dsn: str) -> dict[str, int]:
    """Every document table the database holds (all of them, recheck 9)."""
    from kazma_core.documents import backup_pg

    return backup_pg._document_tables(dsn)


def _not_empty(root: Path) -> bool:
    return root.exists() and any(root.iterdir())


def _matrix(
    op_name: str, backend: str, base: Path, monkeypatch: Any, *, admin_dsn: str = "", control: str = "",
    group: str = "",
) -> list[points.Row]:
    stores = Stores(backend, base)
    cls = OPERATIONS[op_name]
    op = cls(stores, admin_dsn=admin_dsn) if issubclass(cls, Restore) else cls(stores)
    planted: dict[str, Callable[[points.Key], bool]] = {}

    def plant() -> None:
        planted["only"] = _plant(control, monkeypatch)

    def narrowed(key: points.Key) -> bool:
        return planted["only"](key)

    with points.installed(monkeypatch, admin_dsn=admin_dsn):
        return points.run_matrix(op, base, backend=backend, only=narrowed if control else None,
                                 first=GROUPS[group] if group else None, prepared=plant if control else None)


def _plant(control: str, monkeypatch: Any) -> Callable[[points.Key], bool]:
    """A regression an earlier round fixed, put back for a negative control,
    and the steps the control narrows the matrix to."""
    from kazma_core.documents import backup, storage

    if control == "deletion_in_place":
        # Before recheck 8: a pruned backup removed where it stood.
        def in_place(folder: Path) -> bool:
            try:
                shutil.rmtree(folder)
                return True
            except OSError:
                return False

        monkeypatch.setattr(backup, "_delete_backup", in_place)
        return lambda key: key[1] in ("os.unlink", "os.rmdir") and "documents/backup.py" in key[2]
    if control == "loose_sweep":
        # Before recheck 9 (R9-2): any hidden folder named like a leftover removed.
        def loose(dest_dir: Path, prefix: str, now: float) -> None:
            for entry in dest_dir.iterdir():
                if entry.name.startswith(f".{prefix}") and entry.name.endswith((".deleting", ".partial")):
                    shutil.rmtree(entry, ignore_errors=True)

        monkeypatch.setattr(backup, "_sweep_leftovers", loose)
        return lambda key: key[1] == "os.stat" and "documents/backup.py" in key[2]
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
        # Before recheck 8: a copy written straight to its own name, and an
        # import that skips a file already there when it is run again. The
        # fault is the real stream's, part way through the copy's own loop.
        def in_place(src, dst, rel, **_kwargs):
            dst.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with open(src, "rb") as reader, open(dst, "wb") as writer:
                for block in iter(lambda: reader.read(64), b""):
                    digest.update(block)
                    writer.write(block)
            return digest.hexdigest(), backup._object_damage(Path(dst), rel, digest.hexdigest()) is None

        monkeypatch.setattr(backup, "copy_object", in_place)
        return lambda key: key[0] == "stream" and key[1] == "write" and "migration/importer.py" in key[2]
    if control == "no_undo":
        # Before recheck 8: a failed restore left what it had put back.
        from kazma_core.documents import backup_pg

        monkeypatch.setattr(backup_pg, "_undo", lambda *_a, **_k: backup_pg._UndoOutcome())
        return lambda key: key[0] == "process" or (key[1].startswith("open") and "backup_pg.py" in key[2])
    raise ValueError(control)


def _report(rows: list[points.Row], record_property: Any, *, expected: frozenset[str] = frozenset()) -> dict:
    """The matrix's verdict (recheck 9, R9-Q1): every planned fault fired --
    a cell whose fault never fired is a finding, never a pass, and there is
    no share of cells allowed to miss -- every expected family got at least
    one real injection, and no cell found a problem. Baseline, injected and
    unreachable cells are counted apart."""
    text = points.table(rows)
    counts = points.summary(rows)
    print(f"\n{text}\nSUMMARY {json.dumps(counts, sort_keys=True)}")
    record_property("matrix", text)
    record_property("matrix_counts", json.dumps(counts, sort_keys=True))
    assert counts["baseline"] >= 1, "the matrix has no baseline run"
    never = [row for row in rows if row.kind != "baseline" and not row.fired]
    assert not never, "planned faults that never fired:\n" + points.table(never)
    missing = sorted(expected - set(counts["families"]))
    assert not missing, f"no real injection of {missing}: {counts}"
    failed = [row for row in rows if not row.ok]
    assert not failed, "\n" + points.table(failed)
    return counts


def _expected(op_name: str, backend: str, group: str) -> frozenset[str]:
    return EXPECTED[(op_name, backend)] & GROUP_FAMILIES[group]


# ── the tests ─────────────────────────────────────────────────────────────


def _one_parser_registry(monkeypatch: Any) -> None:
    """Every service a matrix builds -- the store's, and the one each check
    reads a restored store or an imported bundle through -- shares one
    parser registry: building one probes every system binary (LibreOffice
    among them) and took seconds a cell. Nothing a matrix fails is in it."""
    from kazma_core.documents import service

    made: list[Any] = []
    real = service.get_parser_registry

    def one() -> Any:
        if not made:
            made.append(real())
        return made[0]

    monkeypatch.setattr(service, "get_parser_registry", one)
    one()


def _sqlite_env(monkeypatch: Any) -> None:
    monkeypatch.setenv("KAZMA_DOCUMENTS_METADATA_BACKEND", "sqlite")
    monkeypatch.setenv("KAZMA_DOCUMENTS_JOBS_BACKEND", "sqlite")
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", _record_alert)
    _one_parser_registry(monkeypatch)


_SQLITE_CELLS = [(op, group) for op in OPERATIONS if op not in POSTGRES_ONLY for group in GROUPS]


@pytest.mark.parametrize(("op_name", "group"), _SQLITE_CELLS)
def test_every_step_of_an_operation_failed_in_turn_on_sqlite(op_name, group, tmp_path, monkeypatch, record_property):
    _sqlite_env(monkeypatch)
    with tests_own():
        rows = _matrix(op_name, "sqlite", tmp_path, monkeypatch, group=group)
    _report(rows, record_property, expected=_expected(op_name, "sqlite", group))


def _child(op_name: str, dsn: str, base: str, admin_dsn: str, queue: Any, control: str = "", group: str = "",
           restart: bool = False) -> None:
    try:
        from tests._pg_child import use_database

        use_database(dsn)
        _arm_if_asked(dsn)
        patch = pytest.MonkeyPatch()
        patch.setattr("kazma_core.observability.ops_alerts.alert", _record_alert)
        _one_parser_registry(patch)
        root = Path(base) / "shared-store"
        patch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: root)
        try:
            with tests_own():
                if restart:
                    rows = [_restart(op_name, "postgres", Path(base), admin_dsn=admin_dsn, dsn=dsn)]
                else:
                    rows = _matrix(op_name, "postgres", Path(base), patch, admin_dsn=admin_dsn, control=control,
                                   group=group)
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


def _in_a_child(op_name: str, tmp_path: Path, private_database: tuple[str, str], control: str = "",
                group: str = "", restart: bool = False) -> list:
    _admin, dsn = private_database
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    # Connection-loss faults end sessions through the private database's own login.
    child = ctx.Process(target=_child, args=(op_name, dsn, str(tmp_path), _admin, queue, control, group, restart))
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


_POSTGRES_CELLS = [(op, group) for op in OPERATIONS for group in GROUPS]


@pytest.mark.postgres
@pytest.mark.parametrize(("op_name", "group"), _POSTGRES_CELLS)
def test_every_step_of_an_operation_failed_in_turn_on_postgres(op_name, group, tmp_path, private_database,
                                                                record_property):
    rows = _in_a_child(op_name, tmp_path, private_database, group=group)
    _report(rows, record_property, expected=_expected(op_name, "postgres", group))


# ── a fault, then a restart ───────────────────────────────────────────────

#: A step that changes what a later run finds (recheck 10, R10-Q3: an open
#: or a close is one only on a handle opened to write; a read's close changes
#: nothing stored). The crash is put at the middle one of a run's such steps,
#: never the first, so something has changed when it dies.
_DURABLE_FILE = ("os.replace", "os.rename", "os.unlink", "os.remove", "os.rmdir", "os.mkdir", "os.open", "open:w",
                 "os.utime")


def _durable(key: points.Key) -> bool:
    family, what, _site = key
    return ((family == "file" and what in _DURABLE_FILE)
            or (family == "stream" and what in ("write", "flush:w", "close:w"))
            or family in ("commit", "process", "backup")
            or (family == "statement" and what.removeprefix("pg:").upper().startswith(points._WRITES)))


def _tree_state(base: Path) -> dict[str, tuple[int, int]]:
    """Every file under *base* with its size and time: what a crash changed."""
    return {p.relative_to(base).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in base.rglob("*") if p.is_file()}


def _restart_point(op_name, events):
    durable = [(key, nth) for key, nth in events if _durable(key)]
    if len(durable) < 2:
        raise RuntimeError(f"{op_name}: no step that changes something before another")
    return durable[len(durable) // 2]


def test_restart_requires_a_change_before_the_interruption():
    step = ("file", "open:w", "case")
    with pytest.raises(RuntimeError, match="no step"):
        _restart_point("control", [(step, 1)])
    assert _restart_point("control", [(step, 1), (step, 2)]) == (step, 2)


def _crash_child(op_name: str, backend: str, base: str, admin_dsn: str, dsn: str, queue: Any) -> None:
    """The run that dies: discovery on a dry case, then a fresh case sent to
    the parent and run until the middle durable step, where the process
    ends (``os._exit``: no ``finally``, no undo, no flush)."""
    import pickle

    try:
        patch = pytest.MonkeyPatch()
        if backend == "sqlite":
            os.environ["KAZMA_DOCUMENTS_METADATA_BACKEND"] = "sqlite"
            os.environ["KAZMA_DOCUMENTS_JOBS_BACKEND"] = "sqlite"
        else:
            from tests._pg_child import use_database

            use_database(dsn)
            _arm_if_asked(dsn)
            root_store = Path(base) / "shared-store"
            patch.setattr("kazma_core.documents.config.get_document_storage_root", lambda: root_store)
        patch.setattr("kazma_core.observability.ops_alerts.alert", _record_alert)
        _one_parser_registry(patch)
        stores = Stores(backend, Path(base))
        cls = OPERATIONS[op_name]
        op = cls(stores, admin_dsn=admin_dsn) if issubclass(cls, Restore) else cls(stores)
        root = os.path.normcase(str(Path(base).resolve())) + os.sep
        with tests_own(), points.installed(patch, admin_dsn=admin_dsn):
            op.prepare(Path(base))
            dry = points.Plan(root=root)
            with points.same_ids(0):
                case = op.case(Path(base) / "dry")
                with points.running(dry):
                    op.run(case)
                op.close(case)
            key, nth = _restart_point(op_name, dry.events)
            note = Path(tempfile.mkdtemp(prefix="crash-note-")) / "ran.json"
            with points.same_ids(1):
                case = op.case(Path(base) / "crash")
                state = {name: value for name, value in vars(op).items() if name != "svc"}
                queue.put(("case", pickle.dumps((state, {k: v for k, v in vars(case).items() if k != "svc"},
                                                 f"{key[0]} {key[1]} @ {key[2]} #{nth}", _tree_state(Path(base)),
                                                 str(note)))))
                plan = points.Plan(faults=[points.Fault("run", key, nth, "crash")], root=root, crash_code=70,
                                   crash_note=str(note), crash_counts=_durable)
                with points.running(plan):
                    op.run(case)
        queue.put(("survived", "the crash never came: the run finished"))
    except BaseException:  # noqa: BLE001 - reported to the parent
        queue.put(("error", traceback.format_exc()))


def _restart(op_name: str, backend: str, base: Path, *, admin_dsn: str = "", dsn: str = "") -> points.Row:
    """One fault-then-restart sequence: a run killed at its middle durable
    step in a child process, then -- in this process, as a new start -- the
    invariants as the dead run left the store, and the run again."""
    import pickle

    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    child = ctx.Process(target=_crash_child, args=(op_name, backend, str(base), admin_dsn, dsn, queue))
    child.start()
    try:
        status, value = queue.get(timeout=600)
        assert status == "case", value
        child.join(120)
        assert not child.is_alive() and child.exitcode == 70, f"the run did not die at its fault ({child.exitcode})"
        assert queue.empty() or queue.get(timeout=5)[0] != "survived"
    finally:
        if child.is_alive():
            child.kill()
            child.join(10)
    state, fields, label, before, note = pickle.loads(value)
    # The intended intermediate state was reached (recheck 10, R10-Q3): steps
    # that change something ran before the crash, and those on disk show.
    ran = json.loads(Path(note).read_text(encoding="utf-8")) if Path(note).is_file() else []
    reached: list[str] = []
    if not ran:
        reached.append("the run died before any step that changes something ran")
    elif any(step.startswith(("file ", "stream ")) for step in ran) and _tree_state(base) == before:
        reached.append(f"the run died after {ran}, and nothing on disk changed")
    stores = Stores(backend, base)
    cls = OPERATIONS[op_name]
    op = cls(stores, admin_dsn=admin_dsn) if issubclass(cls, Restore) else cls(stores)
    vars(op).update(state)
    op.svc = stores.service()  # the new start: a fresh service on the same stores
    case = _Case(**fields)
    if "svc" in vars(case) or op_name not in ("restore", "restore_empty", "restore_occupied", "restore_replace"):
        case.svc = op.svc
    try:
        with points.checking():
            problems = reached + op.after_failure(case, None, ProcessDied("the process died at its fault"))
        problems += op.after_retry(case)
    finally:
        op.close(case)
        op.finish()
    return points.Row(op_name, backend, f"crash at {label}, then a restart", "crash", True, "", problems,
                      families=["restart"])


#: The operations with durable state (each writes a store or a folder).
RESTARTS = ("publication", "settlement", "upgrade", "gc", "backup", "retention", "restore", "export")


@pytest.mark.parametrize("op_name", RESTARTS)
def test_a_fault_then_a_restart_on_sqlite(op_name, tmp_path, monkeypatch, record_property):
    _sqlite_env(monkeypatch)
    with tests_own():
        row = _restart(op_name, "sqlite", tmp_path)
    print(f"\n{points.table([row])}")
    record_property("restart", points.table([row]))
    assert row.ok, points.table([row])


@pytest.mark.postgres
@pytest.mark.parametrize("op_name", RESTARTS)
def test_a_fault_then_a_restart_on_postgres(op_name, tmp_path, private_database, record_property):
    rows = _in_a_child(op_name, tmp_path, private_database, restart=True)
    print(f"\n{points.table(rows)}")
    record_property("restart", points.table(rows))
    assert all(row.ok for row in rows), points.table(rows)


# ── negative controls: a regression put back, and the matrix finds it ────


def _found(rows: list[points.Row], words: str) -> bool:
    return any(words in problem for row in rows for problem in row.problems)


def test_control_the_matrix_finds_a_pruned_backup_removed_where_it_stood(tmp_path, monkeypatch):
    _sqlite_env(monkeypatch)
    with tests_own():
        rows = _matrix("retention", "sqlite", tmp_path, monkeypatch, control="deletion_in_place")
    assert _found(rows, "a backup is left judged"), points.table(rows)


def test_control_the_matrix_finds_a_sweep_that_removes_what_is_not_kazmas(tmp_path, monkeypatch):
    _sqlite_env(monkeypatch)
    with tests_own():
        rows = _matrix("retention", "sqlite", tmp_path, monkeypatch, control="loose_sweep")
    assert _found(rows, "the sweep removed a folder Kazma did not make"), points.table(rows)


def test_control_the_matrix_finds_a_copy_cut_short_at_its_own_name(tmp_path, monkeypatch):
    """The fault is the real stream's, inside the copy's own loop (recheck 9:
    the earlier control replaced the copier and never reached it)."""
    _sqlite_env(monkeypatch)
    with tests_own():
        rows = _matrix("restore", "sqlite", tmp_path, monkeypatch, control="copy_in_place")
    assert _found(rows, "a damaged file was left at its own name"), points.table(rows)


@pytest.mark.postgres
def test_control_the_matrix_finds_a_failed_restore_left_in_place(tmp_path, private_database):
    rows = _in_a_child("restore", tmp_path, private_database, control="no_undo")
    assert _found(rows, "a restore that failed left"), points.table(rows)


@pytest.mark.postgres
def test_control_the_matrix_finds_a_publication_that_consumes_its_evidence(tmp_path, private_database):
    rows = _in_a_child("publication", tmp_path, private_database, control="evidence_consumed")
    assert _found(rows, "its staged evidence is gone"), points.table(rows)


# ── negative controls of each check (recheck 9, R9-Q1; Astra's test_gate.py) ─


def test_control_the_report_refuses_planned_faults_that_never_fired():
    """Astra's ``test_unreached_gate``: a dry row and two planned faults that
    never fired passed (floor(half) reached, the baseline counted)."""
    rows = [points.Row("demo", "sqlite", "(no failure)", "", True, "", [], kind="baseline"),
            points.Row("demo", "sqlite", "open", "permission", False, "", [], families=["file"]),
            points.Row("demo", "sqlite", "open", "io_error", False, "", [], families=["file"])]
    with pytest.raises(AssertionError, match="never fired"):
        _report(rows, lambda *_a: None)
    fired = [rows[0], points.Row("demo", "sqlite", "open", "io_error", True, "", [], families=["file"])]
    with pytest.raises(AssertionError, match="no real injection"):
        _report(fired, lambda *_a: None, expected=frozenset({"file", "stream"}))
    assert _report(fired, lambda *_a: None, expected=frozenset({"file"}))["injected"] == 1


def test_control_the_export_check_finds_missing_originals(tmp_path, monkeypatch):
    """Astra's ``test_missing_original``: both originals removed from a
    finished bundle passed the success check and the retry."""
    _sqlite_env(monkeypatch)
    with tests_own():
        op = Export(Stores("sqlite", tmp_path))
        try:
            op.prepare(tmp_path)
            case = op.case(tmp_path / "case")
            result = op.run(case)
            assert op.after_failure(case, result, None) == []
            originals = list((case.staging / "document-store").rglob("originals/sha256/*/*/*"))
            assert originals
            for path in originals:
                path.unlink()
            found = op.after_failure(case, result, None)
            assert any("lacks" in problem and "originals/" in problem for problem in found), found
        finally:
            op.finish()


def test_control_the_export_check_finds_a_bundle_that_does_not_round_trip(tmp_path, monkeypatch):
    _sqlite_env(monkeypatch)
    with tests_own():
        op = Export(Stores("sqlite", tmp_path))
        try:
            op.prepare(tmp_path)
            case = op.case(tmp_path / "case")
            result = op.run(case)
            db = case.staging / "data" / "documents.db"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("DELETE FROM documents")
            found = op.after_failure(case, result, None)
            assert any("catalog does not hold" in p for p in found), found
            assert any("imported bundle does not read" in p for p in found), found
        finally:
            op.finish()


def test_control_the_backup_check_finds_the_only_good_backup_damaged(tmp_path, monkeypatch):
    """Astra's ``test_incomplete_final``: the JSON files removed from the sole
    good folder, and the failed-run check and the retry both passed."""
    _sqlite_env(monkeypatch)
    with tests_own():
        op = Backup(Stores("sqlite", tmp_path))
        try:
            op.prepare(tmp_path)
            case = op.case(tmp_path / "case")
            assert op.after_failure(case, {"ok": False}, None) == []
            for file in case.good.rglob("*.json"):
                file.unlink()
            assert not _verify(case.good)["ok"]
            found = op.after_failure(case, {"ok": False}, None)
            assert "no backup verifies now: the last good one was lost or damaged" in found, found
            assert "the last good backup's files changed" in found, found
        finally:
            op.finish()


def test_control_the_backup_check_finds_a_failed_folder_that_does_not_say_so(tmp_path, monkeypatch):
    _sqlite_env(monkeypatch)
    with tests_own():
        op = Backup(Stores("sqlite", tmp_path))
        try:
            op.prepare(tmp_path)
            case = op.case(tmp_path / "case")
            (case.dest / "document-store-1700000000-abcdefabcdef").mkdir()
            found = op.after_failure(case, {"ok": False}, None)
            assert any("neither verifies nor says it failed" in p for p in found), found
        finally:
            op.finish()


def test_control_the_restore_check_finds_an_original_missing_and_a_changed_source(tmp_path, monkeypatch):
    _sqlite_env(monkeypatch)
    with tests_own():
        op = Restore(Stores("sqlite", tmp_path))
        try:
            op.prepare(tmp_path)
            case = op.case(tmp_path / "case")
            outcome = op.run(case)
            assert op.after_failure(case, outcome, None) == []
            original = next(rel for rel in op.source.inventory if "originals/" in rel)
            (case.target / original).unlink()
            assert any("lacks" in p for p in op.after_failure(case, outcome, None))
            next(op.source.path.rglob("originals/sha256/*/*/*")).write_bytes(b"changed")
            assert "the backup restored from changed" in op.after_failure(case, outcome, None)
        finally:
            op.finish()


@pytest.mark.postgres
def test_control_the_restore_check_reads_every_document_table(tmp_path, private_database):
    """Recheck 9: the failed-restore check read only ``document_jobs``; a
    left ``document_acl`` passed."""
    psycopg = pytest.importorskip("psycopg")

    admin, _dsn = private_database
    dsn = _new_database(admin, "kazma_matrix_control")
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("CREATE TABLE document_acl (id integer)")
        op = Restore(Stores("postgres", tmp_path), admin_dsn=admin)
        case = _Case(svc=None, source=SimpleNamespace(path=tmp_path, tree=_tree(tmp_path)), target=tmp_path / "t",
                     dsn=dsn, restored=False, theirs={})
        found = op.after_failure(case, None, RuntimeError("failed"))
        assert any("document_acl" in p for p in found), found
    finally:
        _drop_database(admin, dsn)


# ── controls of the harness itself, on a toy operation ───────────────────


class _Toy(points.Operation):
    """Writes four files one by one, each through a stream, after listing
    its folder; on a failure it undoes what it wrote -- and, with *bug*,
    when that undo's own removal fails it empties the whole folder, another
    writer's file too. Only a fault on the undo's path finds the bug."""

    name = "toy"

    def __init__(self, bug: bool) -> None:
        self.bug = bug

    def case(self, folder: Path) -> Any:
        folder.mkdir(parents=True)
        (folder / "theirs.txt").write_text("another writer's", encoding="utf-8")
        return SimpleNamespace(folder=folder, runs=0)

    def run(self, case: Any) -> Any:
        from kazma_core.documents import backup

        return backup._toy_write(case.folder, bug=self.bug)

    def after_failure(self, case: Any, outcome: Any, error: Any) -> list[str]:
        theirs = case.folder / "theirs.txt"
        return [] if theirs.is_file() else ["another writer's file is gone"]

    def after_retry(self, case: Any) -> list[str]:
        self.run(case)
        return self.after_failure(case, None, None)


def _toy_write(folder: Path, *, bug: bool) -> int:
    """The toy operation's body, run as if it were the store's own code."""
    made: list[Path] = []
    try:
        with os.scandir(folder) as entries:
            for _entry in entries:
                pass
        for n in range(4):
            path = folder / f"mine-{n}.txt"
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"part {n}")
            made.append(path)
        for path in made:
            os.unlink(path)
        return len(made)
    except OSError:
        for path in made:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass  # removed before the failure
            except OSError:
                if bug:
                    for entry in folder.iterdir():
                        entry.unlink()
        raise


def _toy_read(path: Path) -> str:
    """The toy's read: a file opened, read and closed."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


@pytest.fixture
def toy(monkeypatch):
    """The toy's body placed in a ``documents`` module, so the harness counts
    its steps as an operation's own."""
    from kazma_core.documents import backup

    for func in (_toy_write, _toy_read):
        code = compile(
            "\n" * (func.__code__.co_firstlineno - 1) + _source_of(func), backup.__file__, "exec")
        namespace: dict[str, Any] = {"Path": Path, "os": os}
        exec(code, namespace)  # noqa: S102 - the test's own toy, given a product module's file name
        monkeypatch.setattr(backup, func.__name__, namespace[func.__name__], raising=False)


def _source_of(func: Callable) -> str:
    import inspect
    import textwrap

    return textwrap.dedent(inspect.getsource(func))


def test_control_the_harness_fails_every_occurrence_and_the_undo_path(tmp_path, monkeypatch, toy):
    """Every occurrence of a step repeated four times is failed (not only the
    first and last); a stream's write and a listing part way get real
    faults; the undo's own steps, seen only after an error, get faults too
    -- and only those find the planted bug."""
    with points.installed(monkeypatch):
        rows = points.run_matrix(_Toy(bug=True), tmp_path / "bug", backend="toy")
    counts = points.summary(rows)
    assert counts["unreachable"] == 0 and counts["after_error"] > 0, points.table(rows)
    assert {"file", "stream", "iterator"} <= set(counts["families"]), counts
    opens = sorted(row.step for row in rows if row.kind == "injected" and " open:w @" in row.step)
    assert any(step.endswith("#2") for step in opens) and any(step.endswith("#3") for step in opens), opens
    assert any(row.failure == "short_write" and row.fired for row in rows)
    found = [row for row in rows if not row.ok]
    assert found and all(row.kind == "after_error" for row in found), points.table(rows)
    with points.installed(monkeypatch):
        clean = points.run_matrix(_Toy(bug=False), tmp_path / "fixed", backend="toy")
    assert all(row.ok for row in clean), points.table(clean)


def test_the_harness_fails_seven_occurrences_with_the_middle_ones():
    """Recheck 10, R10-Q2: for 7 to 11 calls the quartiles fell together and
    six were failed (seven calls: 1, 2, 3, 5, 6, 7 -- never the fourth).
    Every occurrence up to seven; past that exactly seven, the first two and
    last two and the ones nearest each quartile and the median."""
    for count in range(1, 8):
        assert points.occurrences(count) == list(range(1, count + 1)), count
    for count in range(8, 200):
        sample = points.occurrences(count)
        assert len(sample) == 7 and sample == sorted(set(sample)), (count, sample)
        assert sample[:2] == [1, 2] and sample[-2:] == [count - 1, count], (count, sample)
        middle = sample[2:5]
        for target in (count / 4, count / 2, 3 * count / 4):
            assert min(abs(n - target) for n in middle) <= 1.5, (count, sample, target)


def test_control_a_refused_termination_is_not_an_injection(monkeypatch):
    """Recheck 10, R10-Q1 (Astra's ``test_connection_loss_control``): the
    server refused to end the session and the statement then ran; the cell
    was counted as one injection. It is undelivered now, and the report
    fails on it. Control: a termination that ends the session, whose
    statement then fails, is delivered."""
    psycopg = pytest.importorskip("psycopg")
    from types import SimpleNamespace

    def cell(ended: bool) -> points.Row:
        calls: list[str] = []

        def terminate(*_args):
            calls.append("terminate")
            return SimpleNamespace(fetchone=lambda: (ended,))

        def statement(*_args, **_kwargs):
            calls.append("statement")
            if ended:
                raise psycopg.OperationalError("the server closed the connection")
            return 1

        monkeypatch.setattr(psycopg.Cursor, "execute", statement)
        monkeypatch.setitem(points._ADMIN, "conn", SimpleNamespace(closed=False, cursor=lambda: None))
        monkeypatch.setitem(points._ADMIN, "execute", terminate)
        hook = next(f for owner, name, f in points._psycopg_hooks() if owner is psycopg.Cursor and name == "execute")
        cursor = SimpleNamespace(connection=SimpleNamespace(info=SimpleNamespace(
            backend_pid=123, transaction_status=psycopg.pq.TransactionStatus.INTRANS)))
        monkeypatch.setattr(points, "_site", lambda: "toy")
        plan = points.Plan([points.Fault("run", ("statement", "pg:SELECT 1", "toy"), 1, "connection_lost")])
        with points.running(plan):
            try:
                hook(cursor, "SELECT 1")
            except psycopg.OperationalError:
                pass  # the operation may catch it: delivery is the harness's to judge
        assert calls == ["terminate", "statement"]
        return points.Row("demo", "postgres", "SELECT 1", "connection_lost", plan.fired, "", [],
                          families=["statement"], reached=plan.reached, undelivered=points._undelivered(plan))

    baseline = points.Row("demo", "postgres", "(no failure)", "", True, "", [], kind="baseline")
    refused = cell(ended=False)
    assert refused.reached and not refused.fired and "did not end the session" in refused.undelivered
    with pytest.raises(AssertionError, match="never fired"):
        _report([baseline, refused], lambda *_a: None, expected=frozenset({"statement"}))
    assert points.summary([baseline, refused])["undelivered"] == 1
    delivered = cell(ended=True)
    assert delivered.fired
    assert _report([baseline, delivered], lambda *_a: None, expected=frozenset({"statement"}))["injected"] == 1


def test_descriptor_reuse_cannot_turn_a_process_pipe_into_a_document_stream(tmp_path, monkeypatch):
    root = os.path.normcase(str(tmp_path.resolve())) + os.sep
    path = tmp_path / "input"
    path.write_bytes(b"data")
    with points.installed(monkeypatch), points.running(points.Plan(root=root)):
        fd = os.open(path, os.O_RDONLY)
        try:
            assert points._under(fd, root)
        finally:
            os.close(fd)
        assert not points._under(fd, root)
        # A genuine document stream must still be instrumented.
        with os.fdopen(os.open(path, os.O_RDONLY), "rb") as stream:
            assert isinstance(stream, points._Stream)
        read_fd, write_fd = os.pipe()
        try:
            with os.fdopen(read_fd, "rb") as pipe:
                assert not isinstance(pipe, points._Stream)
        finally:
            os.close(write_fd)


def test_a_read_handles_close_is_not_a_step_that_changes_something(tmp_path, monkeypatch, toy):
    """Recheck 10, R10-Q3: two restart points were the close of a file only
    read. A stream's flush and close carry the handle's mode, and only a
    write handle's are steps that change something (where a restart's crash
    goes)."""
    from kazma_core.documents import backup

    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "read-me.txt").write_text("x", encoding="utf-8")
    root = os.path.normcase(str(tmp_path.resolve())) + os.sep
    plan = points.Plan(root=root)
    with points.installed(monkeypatch), points.running(plan):
        backup._toy_write(folder, bug=False)
        backup._toy_read(folder / "read-me.txt")
    closes = {key for key in plan.seen["run"] if key[0] == "stream" and key[1].startswith("close")}
    assert {key[1] for key in closes} == {"close:w", "close:r"}, closes
    assert all(_durable(key) == (key[1] == "close:w") for key in closes), closes
    opens = {key for key in plan.seen["run"] if key[0] == "file" and key[1].startswith("open")}
    assert {key[1] for key in opens} == {"open:w", "open:r"}, opens
    assert all(_durable(key) == (key[1] == "open:w") for key in opens), opens
