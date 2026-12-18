"""Admission, persistence and ordering of Knowledge Library crawls."""
from __future__ import annotations

import contextlib

import pytest
from kazma_core.stores import knowledge_ingest as ki
from kazma_core.web_acquire import crawl_jobs
from kazma_core.web_acquire.result import AcquisitionError, FetchResult
from tests.test_knowledge_crawl_journal import journal  # noqa: F401

SEED = "https://example.test/"


def test_large_frontier_round_trip_and_budget(journal, monkeypatch):
    urls = [SEED + str(n) for n in range(10000)]
    job = crawl_jobs.start("docs", SEED, {"max_pages": len(urls)})
    try:
        with pytest.raises(AcquisitionError, match="budget"):
            job.frontier([url + "x" * 500 for url in urls])
        assert not job.read()["discovered"]
        job.frontier(urls)
        for url in (urls[0], urls[64], urls[-1]):
            assert job.begin_page(url)
            job.receipt(FetchResult(ok=True, url=url))
            job.end_page(url, digest="0123")
            assert not job.begin_page(url)
        pages = job.read()["pages"]
        assert [p["url"] for p in pages] == urls
        assert sum(bool(p["receipt"]) for p in pages) == 1
        assert pages[-1]["digest"] == "0123"
    finally:
        job.finish("interrupted")
    assert crawl_jobs.inspect_jobs(job.job_id)["pages"] == pages


def test_packed_walk_survives_interruption(journal):
    urls = [SEED + str(n) for n in range(5000)]
    job = crawl_jobs.start("docs", SEED, {"max_pages": 5000})
    state = dict(stage="bfs", queue=[[url, 1] for url in urls[1:]], known=urls, ordered=[],
                 extra=[], ambiguous=[], visited=1, inflight=[urls[0], 0], limited=False)
    try:
        job.discovery(state)
        assert job.read()["discovery"] == state
        with pytest.raises(AcquisitionError):
            job.discovery(dict(state, queue=[[SEED, 99]]))
        block = crawl_jobs._pack_list(urls)
        with pytest.raises(AcquisitionError):
            crawl_jobs._unpack_list([10, block[1]])
    finally:
        job.finish("interrupted")
    saved = crawl_jobs.inspect_jobs(job.job_id)["discovery"]
    assert saved["ambiguous"] == [urls[0]]
    assert saved["queue"] == state["queue"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [1000, 5000, 10000])
async def test_failed_walk_stops_at_four_times_the_limit(monkeypatch, cap):
    seen = []
    links = tuple(SEED + str(n) for n in range(4 * cap + 1))

    async def fetch(url, **kwargs):
        seen.append(url)
        return FetchResult(ok=url == SEED, url=url, links=links if url == SEED else (), links_complete=True)

    monkeypatch.setattr(ki, "_kb_max_pages", lambda: cap)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    assert await ki._bfs_discover(SEED, "domain") == [SEED]
    assert len(seen) == 4 * cap
    assert links[-1] not in seen
