"""A dead-lettered document job is an open problem while the page says so.

Live, 6 Dec 2026: Documents' Operations read "status: degraded,
dead_letter_present, Dead letters: 1" while the Dashboard's Open problems
said "Nothing is wrong right now": the job's run incident had expired after
a week, and the job stayed dead-lettered. Now both read one store by one
rule (``documents.dead_letters``): for every state below, the Operations
card's ``dead_letter_present`` and the Dashboard's problem agree.

Negative control: the problem list without the new source (as it was)
says nothing while the page says degraded.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core import config_store
from kazma_core.documents import ingestion
from kazma_core.documents.capacity import DocumentCapacityGuard
from kazma_core.documents.config import get_document_config
from kazma_core.documents.jobs import DocumentJobRepository
from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.repository import DocumentRepository
from kazma_core.observability import open_problems as op
from kazma_core.runs import incidents
from kazma_core.spaces import scope


class _Incidents:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def live(self, *, space=None):
        return [r for r in self.rows if space is None or r.get("space") == space]


@pytest.fixture
def world(tmp_path: Path, monkeypatch):
    settings = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: settings)
    root = tmp_path / "store"
    cfg = replace(get_document_config(), storage_root=root)
    repo = DocumentRepository(str(root / "documents.db"), tenant_quota_bytes=10_000_000)
    jobs = DocumentJobRepository(repo, jitter=lambda _b: 0)
    monkeypatch.setattr(ingestion, "peek_ingestion_service", lambda: SimpleNamespace(jobs=jobs))
    found = _Incidents()
    monkeypatch.setattr(incidents, "get_incident_store", lambda: found)
    monkeypatch.setattr(scope, "spaces_enforced", lambda: False)
    guard = DocumentCapacityGuard(config=cfg, jobs=jobs, storage_root=cfg.storage_root)
    yield SimpleNamespace(repo=repo, repo_root=root, jobs=jobs, guard=guard, incidents=found)
    settings.close()
    repo.close() if hasattr(repo, "close") else None


def _job(world, tenant: str, key: str):
    doc = world.repo.create_document(tenant_id=tenant, owner_id="o", title=f"Doc {key}")
    sha = hashlib.sha256(f"{tenant}{key}".encode()).hexdigest()
    blob = world.repo.register_blob(tenant_id=tenant, sha256=sha, byte_size=1, storage_kind="quarantine")
    ver = world.repo.create_version(tenant_id=tenant, document_id=doc.id, actor_id="o", source_blob_id=blob.id,
                                    source_sha256=sha, original_filename="f", mime_type="text/plain")
    return world.jobs.enqueue(tenant_id=tenant, workspace_id="w", document_id=doc.id, version_id=ver.id,
                              idempotency_key=key)


def _dead_letter(world, job):
    """received -> quarantined -> validating -> dead_letter, as the worker moves it."""
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING):
        job = world.jobs.transition(tenant_id=job.tenant_id, job_id=job.id, expected_state=job.state,
                                    expected_version=job.version, new_state=state)
    return world.jobs.transition(tenant_id=job.tenant_id, job_id=job.id, expected_state=job.state,
                                 expected_version=job.version, new_state=DocumentJobState.DEAD_LETTER,
                                 error_code="parse_failed", error_message="the parser gave up")


def _says(world, tenant: str | None = None) -> tuple[bool, list[dict]]:
    """What the page says (``dead_letter_present``) and what the Dashboard lists."""
    snap = world.guard.snapshot(tenant_id=tenant or "t1")
    problems = op.open_problems(sources=(op._document_dead_letters,))["problems"]
    return "dead_letter_present" in snap["degraded_reasons"], problems


def test_nothing_dead_lettered_nothing_said_on_either(world):
    _job(world, "t1", "k1")
    page, problems = _says(world)
    assert page is False and problems == []


def test_a_dead_letter_is_said_on_both_with_its_time_and_a_way_to_it(world):
    _job(world, "t1", "k1")
    dead = _dead_letter(world, _job(world, "t1", "k2"))
    page, problems = _says(world)
    assert page is True
    assert len(problems) == 1, problems
    problem = problems[0]
    assert problem["source"] == "documents" and problem["count"] == 1
    assert problem["link"] == f"/documents?job={dead.id}"
    # When the condition began: when the job was dead-lettered.
    assert problem["since"] == pytest.approx(datetime.fromisoformat(dead.updated_at).timestamp(), abs=1)
    assert "parse_failed" in problem["detail"]


def test_a_new_dead_letter_shows_again_after_an_acknowledgement(world):
    _dead_letter(world, _job(world, "t1", "k1"))
    first = _says(world)[1][0]
    op.acknowledge(first["id"], "owner")
    assert _says(world)[1] == []
    _dead_letter(world, _job(world, "t1", "k2"))
    again = _says(world)[1]
    assert len(again) == 1 and again[0]["count"] == 2 and again[0]["id"] != first["id"]


def test_a_live_incident_is_not_said_twice(world):
    dead = _dead_letter(world, _job(world, "t1", "k1"))
    world.incidents.rows.append({"run_id": f"document_job:{dead.id}", "space": "t1"})
    assert _says(world)[1] == []


def test_with_spaces_each_space_sees_its_own_on_both(world, monkeypatch):
    _dead_letter(world, _job(world, "t1", "k1"))
    _job(world, "t2", "k2")
    monkeypatch.setattr(scope, "spaces_enforced", lambda: True)
    with scope.bind_scope("t1", "acc-1"):
        page, problems = _says(world, "t1")
        assert page is True and len(problems) == 1
    with scope.bind_scope("t2", "acc-2"):
        page, problems = _says(world, "t2")
        assert page is False and problems == []
    # No space bound: the list shows nothing; the install's health keeps its count.
    assert op.open_problems(sources=(op._document_dead_letters,))["problems"] == []
    assert world.guard.snapshot()["queue"]["dead_letter"] == 1


def test_the_dashboard_reads_the_source():
    assert op._document_dead_letters in op._SOURCES
    assert op._document_dead_letters not in op._INSTALL_SOURCES  # a space's, like its incidents


def test_control_without_the_source_the_two_disagreed(world):
    _dead_letter(world, _job(world, "t1", "k1"))
    snap = world.guard.snapshot(tenant_id="t1")
    old_sources = tuple(s for s in op._SOURCES if s is not op._document_dead_letters)
    assert "dead_letter_present" in snap["degraded_reasons"]
    assert op._document_dead_letters not in old_sources


# ── a deleted document's dead letter: nothing left to retry (2026-12) ─────
#
# Deleting a document left its failed job dead-lettered: the page still said
# "degraded, dead_letter_present" and the Dashboard still said "press Retry"
# on a document the person had removed, whose retry is refused. A dead letter
# stands while its document is in the library, by the one rule both read.


@pytest.fixture
def library_world(world, monkeypatch):
    """*world* with its document store: the service's ``repository``, and the
    guard the service builds (``library=``)."""
    monkeypatch.setattr(ingestion, "peek_ingestion_service",
                        lambda: SimpleNamespace(jobs=world.jobs, repository=world.repo))
    return world


def _guard(world):
    cfg = replace(get_document_config(), storage_root=world.repo_root)
    return DocumentCapacityGuard(config=cfg, jobs=world.jobs, storage_root=cfg.storage_root, library=world.repo)


def _delete(world, job):
    world.repo.tombstone_document(tenant_id=job.tenant_id, document_id=job.document_id, actor_id="o",
                                  reason="user_requested")


def test_deleting_the_document_closes_its_dead_letter_on_both(library_world):
    world = library_world
    kept = _dead_letter(world, _job(world, "t1", "k1"))
    gone = _dead_letter(world, _job(world, "t1", "k2"))
    _delete(world, gone)
    # What the problem's Retry would act on is not there any more.
    assert world.repo.get_document(tenant_id="t1", document_id=gone.document_id) is None
    problems = op.open_problems(sources=(op._document_dead_letters,))["problems"]
    assert len(problems) == 1 and problems[0]["count"] == 1, problems
    assert problems[0]["link"] == f"/documents?job={kept.id}"
    assert gone.id[:8] not in problems[0]["detail"]
    snap = _guard(world).snapshot(tenant_id="t1")
    assert snap["queue"]["dead_letter"] == 1
    assert "dead_letter_present" in snap["degraded_reasons"]
    # The last one deleted too: neither says anything.
    _delete(world, kept)
    assert op.open_problems(sources=(op._document_dead_letters,))["problems"] == []
    snap = _guard(world).snapshot(tenant_id="t1")
    assert snap["queue"]["dead_letter"] == 0 and "dead_letter_present" not in snap["degraded_reasons"]


def test_a_document_store_that_cannot_answer_keeps_the_dead_letter_said(library_world, monkeypatch):
    world = library_world
    _dead_letter(world, _job(world, "t1", "k1"))

    def broken(**_kw):
        raise OSError("the document store is away")

    monkeypatch.setattr(world.repo, "get_document", broken)
    assert len(op.open_problems(sources=(op._document_dead_letters,))["problems"]) == 1
    assert _guard(world).snapshot(tenant_id="t1")["queue"]["dead_letter"] == 1


def test_control_without_the_library_a_deleted_documents_dead_letter_stood(library_world):
    """The reading as it was (the job queue alone): the deleted document's
    dead letter still counted, on the page and on the Dashboard."""
    from kazma_core.documents.dead_letters import standing_dead_letters

    world = library_world
    gone = _dead_letter(world, _job(world, "t1", "k1"))
    _delete(world, gone)
    letters, count = standing_dead_letters(world.jobs, None, tenant_id="t1")
    assert count == 1 and [job.id for job in letters] == [gone.id]
    assert world.guard.snapshot(tenant_id="t1")["queue"]["dead_letter"] == 1  # a guard with no library
    assert standing_dead_letters(world.jobs, world.repo, tenant_id="t1") == ([], 0)


def test_the_problem_says_delete_is_a_way_out_in_both_languages():
    from kazma_ui.i18n import TRANSLATIONS

    todo, closes = TRANSLATIONS["problems.todo.documents"], TRANSLATIONS["problems.resolved.documents"]
    assert "Delete / Archive" in todo["en"] and "«حذف / أرشفة»" in todo["ar"]
    assert "deleted" in closes["en"] and "حذف مستندها" in closes["ar"]


def test_the_service_gives_its_guard_the_document_store():
    import inspect

    source = inspect.getsource(ingestion.DocumentIngestionService.__init__)
    assert "library=self.repository" in source


@pytest.mark.parametrize("lang,one,three", [
    ("en", "A document could not be processed after every retry",
     "3 documents could not be processed after every retry"),
    ("ar", "تعذّرت معالجة مستند بعد كل المحاولات", "تعذّرت معالجة 3 مستندات بعد كل المحاولات"),
])
def test_the_page_titles_it_in_its_language(lang, one, three):
    from kazma_ui.i18n import TRANSLATIONS
    from kazma_ui.problems_api import _word_title

    for count, words in ((1, one), (3, three)):
        problem = {"source": "documents", "reason": "dead_letter", "count": count, "title": "x"}
        _word_title(problem, lang)
        assert problem["title"] == words
    for key in ("problems.source.documents", "problems.todo.documents", "problems.resolved.documents"):
        assert TRANSLATIONS[key]["en"] and TRANSLATIONS[key]["ar"]


# ── a retry closes the failure; every failure is counted (2026-12) ─────────
#
# A successful Retry left the old job dead-lettered: the page stayed
# "degraded" and the Dashboard said it again once its incident expired. And
# the Dashboard counted the newest 50 it listed, after taking out those a
# live incident said: 51 failures read 50, and with incidents on the newest
# 50 the older one was not said at all.


def _to_ready(world, job):
    """A retry's job driven through every stage to ready, as the worker does."""
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        job = world.jobs.transition(tenant_id=job.tenant_id, job_id=job.id, expected_state=job.state,
                                    expected_version=job.version, new_state=state)
    job = world.jobs.claim_next(owner="w", lease_seconds=60, tenant_id=job.tenant_id)
    for state in (DocumentJobState.NORMALIZING, DocumentJobState.INDEXING, DocumentJobState.VERIFYING,
                  DocumentJobState.READY):
        job = world.jobs.transition(tenant_id=job.tenant_id, job_id=job.id, expected_state=job.state,
                                    expected_version=job.version, new_state=state, lease_owner="w")
    return job


def _successor(world, dead, key: str):
    return world.jobs.enqueue(tenant_id=dead.tenant_id, workspace_id="w", document_id=dead.document_id,
                              version_id=dead.version_id, idempotency_key=key)


@pytest.mark.parametrize("key", ["retry:{id}", "retry:{id}:3f2b"], ids=["one-successor", "older-build"])
def test_a_successful_retry_closes_the_failure_on_both(world, key):
    dead = _dead_letter(world, _job(world, "t1", "k1"))
    assert _says(world)[0] is True
    retry = _successor(world, dead, key.format(id=dead.id))
    assert world.jobs.retry_successor(tenant_id="t1", job_id=dead.id).id == retry.id
    assert _to_ready(world, retry).state is DocumentJobState.READY
    page, problems = _says(world)
    assert page is False and problems == [], problems
    assert world.guard.snapshot(tenant_id="t1")["queue"]["dead_letter"] == 0


def test_a_retry_that_fails_too_is_one_failure_not_two(world):
    dead = _dead_letter(world, _job(world, "t1", "k1"))
    again = _dead_letter(world, _successor(world, dead, f"retry:{dead.id}"))
    page, problems = _says(world)
    assert page is True and problems[0]["count"] == 1, problems
    assert problems[0]["link"] == f"/documents?job={again.id}"


def test_control_a_job_that_is_not_a_retry_leaves_the_failure_open(world):
    dead = _dead_letter(world, _job(world, "t1", "k1"))
    _to_ready(world, _successor(world, dead, f"upload:{dead.id}"))
    assert _says(world)[0] is True and _says(world)[1][0]["count"] == 1


def test_the_dashboard_counts_every_failure_not_the_newest_fifty(world):
    jobs = [_dead_letter(world, _job(world, "t1", f"k{n}")) for n in range(51)]
    page, problems = _says(world)
    assert page is True
    assert problems[0]["count"] == 51, problems[0]["title"]
    assert world.guard.snapshot(tenant_id="t1")["queue"]["dead_letter"] == 51
    # Live incidents on the newest 50: the oldest failure is still said.
    newest = {str(job.id) for job in world.jobs.dead_letter_jobs(tenant_id="t1", limit=50)}
    oldest = next(job for job in jobs if str(job.id) not in newest)
    world.incidents.rows.extend({"run_id": f"document_job:{job_id}", "space": "t1"} for job_id in newest)
    problems = _says(world)[1]
    assert len(problems) == 1 and problems[0]["count"] == 1, problems
    assert problems[0]["link"] == f"/documents?job={oldest.id}"
