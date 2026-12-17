"""Resume picks up where the crawl stopped: its retries and its refusals.

A resumed crawl started with a fresh retry allowance and a forgotten run of
refusals: a site that kept refusing got ten more pages and twenty more
retries after every interruption. Both are kept with the crawl's pages now;
only Resume of a crawl the refusing site stopped asks the site again from a
clean run.
"""
from __future__ import annotations

import contextlib

import pytest
from kazma_core import config_store
from kazma_core.web_acquire import crawl_jobs, page_outcome
from kazma_core.web_acquire.result import FetchResult

SEED = "https://docs.example.test/"


@pytest.fixture
def journal(tmp_path, monkeypatch):
    store = config_store.ConfigStore(str(tmp_path / "journal.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    yield store
    store.close()


def _ok(url):
    return FetchResult(ok=True, url=url, final_url=url, text=f"# {url}\n\n" + "useful words " * 40, http_status=200)


def _refused(url):
    return FetchResult(ok=False, url=url, error=f"challenge for {url}", error_code="challenge_page",
                       http_status=403)


def _server_down(url):
    return FetchResult(ok=False, url=url, error=f"HTTP 503 for {url}", error_code="http_error", http_status=503)


@pytest.fixture
def scripted(tmp_path, monkeypatch):
    import kazma_core.security.ssrf as ssrf
    from kazma_core.stores import knowledge_ingest as ki
    from kazma_core.stores.knowledge import KnowledgeStore
    from kazma_core.stores.knowledge_index import KnowledgeIndex

    store = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    store.create_library("docs", "Docs")
    index = KnowledgeIndex(store)
    index._vector_store_for = lambda _lib: type("V", (), {"available": False})()  # type: ignore[method-assign]
    state = {"script": {}, "calls": []}

    async def fetch(url, **kwargs):
        state["calls"].append(url)
        return state["script"][url](url)

    async def discover(*a, **k):
        return list(state["script"])

    monkeypatch.setattr(ssrf, "validate_url", lambda *a, **k: ())
    monkeypatch.setattr(ki, "kb_discover_pages", discover)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_kb_delay_ms", lambda: 0)
    monkeypatch.setattr(ki, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: index)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    monkeypatch.setattr(ki, "_save_provenance", lambda *a: None)
    monkeypatch.setattr(ki, "_PAGE_RETRY_WAITS", (0, 0))
    yield state
    store.close()


def _script(state, answers):
    urls = [f"{SEED}p{n:02d}" for n in range(len(answers))]
    state["script"].update(zip(urls, answers))
    return urls


async def _run_until(job_id, stop_at=None, *, resume=False):
    """Run the crawl; with *stop_at*, interrupt it as that page starts."""
    from kazma_core.stores import knowledge_ingest as ki

    async with contextlib.aclosing(ki.ingest_site("docs", SEED, job_id=job_id, resume=resume)) as updates:
        async for update in updates:
            if stop_at is not None and update.phase == "fetch" and update.current_url == stop_at:
                break
    return crawl_jobs.inspect_jobs(job_id)


@pytest.mark.asyncio
async def test_a_resumed_crawl_remembers_the_run_of_refusals(journal, scripted):
    streak = page_outcome.REFUSAL_STREAK
    urls = _script(scripted, [_refused] * (streak - 1) + [_refused] * 20)
    row = await _run_until("refusing", stop_at=urls[streak - 1])
    assert row["status"] == "interrupted"
    scripted["calls"].clear()
    row = await _run_until("refusing", resume=True)
    # One more refusal reaches the streak: the crawl stops again at once.
    assert scripted["calls"] == [urls[streak - 1]]
    assert row["interrupted_by"] == "site_refusing"


@pytest.mark.asyncio
async def test_a_resumed_crawl_has_only_the_retries_it_had_left(journal, scripted):
    from kazma_core.stores import knowledge_ingest as ki

    pairs = ki._PAGE_RETRY_BUDGET // 2  # each down page spends two retries
    urls = _script(scripted, [_server_down, _ok] * pairs + [_server_down, _ok])
    row = await _run_until("retries", stop_at=urls[2 * pairs])
    assert row["status"] == "interrupted"
    scripted["calls"].clear()
    await _run_until("retries", resume=True)
    assert scripted["calls"].count(urls[2 * pairs]) == 1  # no retry left to spend


@pytest.mark.asyncio
async def test_an_owner_resume_of_a_crawl_a_refusing_site_stopped_asks_the_site_again(journal, scripted):
    """The control: Resume after the site refused is the owner asking again,
    so the run of refusals starts over there (and only there)."""
    streak = page_outcome.REFUSAL_STREAK
    urls = _script(scripted, [_refused] * streak + [_refused] * 3 + [_ok] * 2)
    row = await _run_until("stopped-by-site")
    assert row["interrupted_by"] == "site_refusing"
    scripted["calls"].clear()
    row = await _run_until("stopped-by-site", resume=True)
    assert scripted["calls"] == urls[streak:]
    assert row["status"] == "partial"


# ── A research crawl ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_resumed_research_crawl_remembers_the_run_of_refusals(journal, tmp_path, monkeypatch):
    from kazma_core.tools import web_research as wr

    seed = "https://docs.example/"
    pages = [f"{seed}p{n:02d}" for n in range(30)]
    calls: list[str] = []
    crash = {"at": pages[page_outcome.REFUSAL_STREAK - 1]}

    async def public(*args, **kwargs):
        return ("93.184.216.34",)

    async def fetch(url, **kwargs):
        calls.append(url)
        if url == seed:
            return FetchResult(ok=True, url=url, text="seed page", links_complete=True, links=tuple(pages))
        if crash.get("at") == url:
            del crash["at"]
            raise RuntimeError("the process ended here")
        return _refused(url)

    monkeypatch.setattr(wr, "_workspace_root", lambda: tmp_path / "workspace")
    monkeypatch.setattr("kazma_core.web_acquire.dns_worker.validate_public_url", public)
    monkeypatch.setattr(wr, "_central_fetch", fetch)
    options = dict(max_pages=40, max_depth=1, delay_ms=0, save=False, respect_robots=False)
    with pytest.raises(RuntimeError):
        await wr.crawl_site(seed, **options)
    row, = crawl_jobs.inspect_jobs()
    assert row["status"] == "interrupted"
    calls.clear()
    report = await wr.crawl_site(seed, resume_job_id=row["job_id"], **options)
    # Nine refusals before the stop, the page it stopped on left uncertain:
    # the next refusal completes the run of ten.
    assert calls == [pages[page_outcome.REFUSAL_STREAK]], calls
    assert "Stopped: The site refused 10 pages in a row" in report
