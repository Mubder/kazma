"""A crawl keeps its resume point through new admissions and an early Stop.

- A stopped crawl's pending pages were evicted from the journal by new
  crawls, as if it had finished: its Resume answered "unknown job".
- A Stop that came before the crawl's task first ran left the crawl's claim
  held for the life of the process: Stop answered "still running" and no
  other crawl of the library could start.
"""
from __future__ import annotations

import asyncio
import contextlib
import time

import pytest
from kazma_core import config_store
from kazma_core.web_acquire import crawl_jobs
from kazma_core.web_acquire.result import AcquisitionError, FetchResult

SEED = "https://docs.example.test/"


@pytest.fixture
def journal(tmp_path, monkeypatch):
    store = config_store.ConfigStore(str(tmp_path / "journal.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    yield store
    store.close()


def _policy() -> dict:
    return {"mode": "local_only", "scope": "tree", "max_pages": 10}


def _finished(job_id: str, age: float) -> dict:
    now = time.time() - age
    return dict(job_id=job_id, library_id=f"lib-{job_id}", seed=SEED, policy={"mode": "local_only"},
                pages=[{"url": SEED + job_id, "status": "completed", "receipt": None, "error": ""}],
                discovered=True, claim="0" * 32, owner=None, status="completed", created_at=now,
                updated_at=now, fetched=1, failed=0, ingested=1, skipped=0, pages_unchanged=0, progress={})


def _stopped_crawl(library: str, age: float) -> str:
    """A crawl stopped with one page stored and one still pending."""
    job = crawl_jobs.start(library, SEED, _policy(), kind="site")
    job.update(lambda row: row.update(generation="made-once"))
    job.frontier([SEED + "a", SEED + "b"])
    assert job.begin_page(SEED + "a")
    job.end_page(SEED + "a", new=1)
    job.finish("interrupted")
    crawl_jobs._mutate(lambda jobs: jobs[job.job_id].update(updated_at=time.time() - age))
    return job.job_id


def _fill(count: int) -> None:
    def change(jobs):
        for n in range(count):
            jobs[f"old-{n}"] = _finished(f"old-{n}", 60.0 - n)
    crawl_jobs._mutate(change)


# ── The journal keeps a stopped crawl's pending pages ───────────────────────


def test_new_crawls_never_evict_a_stopped_crawls_pending_pages(journal):
    stopped = _stopped_crawl("lib-stopped", age=3600.0)  # the oldest row of all
    _fill(crawl_jobs._MAX_JOBS - 1)
    crawl_jobs.start("lib-new", "https://new.example.test/", _policy(), kind="site").finish("completed")
    row = crawl_jobs.inspect_jobs(stopped)
    assert row is not None and row["status"] == "interrupted"
    assert [page["status"] for page in row["pages"]] == ["completed", "pending"]
    assert crawl_jobs.inspect_jobs("old-0") is None  # a finished crawl made room instead


def test_a_journal_of_crawls_waiting_for_resume_refuses_a_new_crawl(journal):
    for n in range(crawl_jobs._MAX_JOBS):
        _stopped_crawl(f"lib-{n}", age=60.0 + n)
    with pytest.raises(AcquisitionError) as refused:
        crawl_jobs.start("lib-new", "https://new.example.test/", _policy(), kind="site")
    assert refused.value.code == "resource_limit" and "Resume" in str(refused.value)
    assert len(crawl_jobs.inspect_jobs()) == crawl_jobs._MAX_JOBS


def test_the_finished_purge_keeps_crawls_waiting_for_resume_unless_asked(journal):
    stopped = _stopped_crawl("lib-stopped", age=60.0)
    _fill(2)
    assert crawl_jobs.purge_terminal() == 2
    assert crawl_jobs.inspect_jobs(stopped) is not None
    assert crawl_jobs.purge_terminal(include_interrupted=True) == 1
    assert crawl_jobs.inspect_jobs(stopped) is None


def test_resume_and_retention_require_the_original_library_generation(journal):
    bound = _stopped_crawl("existing", age=1)
    lost = crawl_jobs.start("missing", SEED, _policy(), kind="site")
    lost.finish("interrupted", interrupted_by="process_ended")
    card = crawl_jobs.projection(lost.job_id)
    assert not card["resume_available"] and card["resume_until"] is None
    assert not crawl_jobs.claim_auto_resume(lost.job_id)
    assert crawl_jobs.purge_terminal() == 1
    assert crawl_jobs.inspect_jobs(lost.job_id) is None
    assert crawl_jobs.projection(bound)["resume_available"]


def test_a_stopped_crawl_past_its_resume_window_may_make_room(journal):
    stopped = _stopped_crawl("lib-stopped", age=crawl_jobs.RESUME_KEPT_S + 60.0)
    _fill(crawl_jobs._MAX_JOBS - 1)
    crawl_jobs.start("lib-new", "https://new.example.test/", _policy(), kind="site").finish("completed")
    assert crawl_jobs.inspect_jobs(stopped) is None


# ── A Stop before the crawl's task first runs ──────────────────────────────


def _ok(url):
    return FetchResult(ok=True, url=url, final_url=url, text=f"# {url}\n\n" + "useful words " * 40, http_status=200)


@pytest.fixture
def library(tmp_path, monkeypatch):
    import kazma_core.security.ssrf as ssrf
    from kazma_core.stores import knowledge, knowledge_index
    from kazma_core.stores import knowledge_ingest as ki
    from kazma_core.stores.knowledge import KnowledgeStore
    from kazma_core.stores.knowledge_index import KnowledgeIndex

    store = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    store.create_library("docs", "Docs", seed_url=SEED)
    index = KnowledgeIndex(store)
    index._vector_store_for = lambda _lib: type("V", (), {"available": False})()  # type: ignore[method-assign]

    async def discover(*a, **k):
        return [SEED + "a"]

    monkeypatch.setattr(ssrf, "validate_url", lambda *a, **k: ())
    monkeypatch.setattr(ki, "kb_discover_pages", discover)
    monkeypatch.setattr(ki, "_web_fetch_text", lambda url, **k: asyncio.sleep(0, _ok(url)))
    monkeypatch.setattr(ki, "_kb_delay_ms", lambda: 0)
    for module in (ki, knowledge):
        monkeypatch.setattr(module, "get_knowledge_store", lambda: store)
    for module in (ki, knowledge_index):
        monkeypatch.setattr(module, "get_knowledge_index", lambda: index)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    monkeypatch.setattr(ki, "_save_provenance", lambda *a: None)
    yield store
    store.close()


def _refresh_route():
    from kazma_ui import kb_api

    router = kb_api.create_kb_router()
    return next(route.endpoint for route in router.routes
                if route.path.endswith("/libraries/{library_id}/refresh"))


async def _settled(job_id):
    for _ in range(200):
        row = crawl_jobs.inspect_jobs(job_id)
        if row["status"] != "running":
            return row
        await asyncio.sleep(0.05)
    raise AssertionError("the crawl did not finish")


def _answer(response):
    """A route's answer as a dict (a refusal is a JSONResponse)."""
    import json

    if isinstance(response, dict):
        return response
    return json.loads(response.body)


def _crawl_task(job_id):
    from kazma_core.background import background_tasks

    return next(task for task in background_tasks() if task.get_name() == f"kb-crawl:{job_id}")


@pytest.mark.asyncio
async def test_requestless_refresh_cannot_authorize_unlimited_work(journal, library):
    await asyncio.to_thread(library.set_crawl_page_limit, "docs", 0)
    response = await _refresh_route()("docs")
    assert response.status_code == 403 and _answer(response)["code"] == "admin_limit"
    assert not await asyncio.to_thread(crawl_jobs.inspect_jobs)


@pytest.mark.asyncio
async def test_a_stop_before_the_crawl_first_runs_ends_it_as_stopped(journal, library):
    refresh = _refresh_route()
    started = await refresh("docs")
    job_id = started["job_id"]
    # No await between the start and the Stop: the crawl's task never ran.
    assert await crawl_jobs.stop(job_id, wait_s=2.0) is True
    row = crawl_jobs.inspect_jobs(job_id)
    assert row["status"] == "interrupted" and row["interrupted_by"] == "stopped"
    again = _answer(await refresh("docs"))  # the library is free for another crawl
    assert again.get("ok") is True, again
    assert (await _settled(again["job_id"]))["status"] == "completed"


@pytest.mark.asyncio
async def test_a_crawl_task_cancelled_before_it_ran_frees_its_library(journal, library):
    refresh = _refresh_route()
    started = await refresh("docs")
    task = _crawl_task(started["job_id"])
    task.cancel()  # as the server's drain does at a stop
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    again = _answer(await refresh("docs"))
    assert again.get("ok") is True, again
    assert (await _settled(again["job_id"]))["status"] == "completed"
    assert crawl_jobs.inspect_jobs(started["job_id"])["status"] == "interrupted"
