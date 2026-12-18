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


def test_one_live_install_limit(journal, monkeypatch):
    from kazma_core.settings_validation import SettingRejected, validate_setting
    from kazma_core.web_acquire.profiles import CRAWL_PROFILES, get_crawl_profile

    monkeypatch.delenv("KAZMA_KB_MAX_PAGES", raising=False)
    assert ki._kb_max_pages() == 1000
    monkeypatch.setenv("KAZMA_KB_MAX_PAGES", "312")
    assert CRAWL_PROFILES["kb_site"].max_pages == 312
    pages, category = validate_setting("knowledge.max_pages", 2500)
    journal.set("knowledge.max_pages", pages, category=category)
    assert ki._kb_max_pages() == get_crawl_profile("docs").max_pages == 2500
    assert CRAWL_PROFILES["research_brief"].max_pages == 8
    for bad in (False, True, "100", 1.5, 0, -1, ki.KB_PAGE_CEILING + 1):
        with pytest.raises(SettingRejected):
            validate_setting("knowledge.max_pages", bad)


def test_only_an_admin_can_save_the_limit(journal, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth
    from kazma_ui.routes_direct.settings import register_settings_routes

    app = FastAPI()
    register_settings_routes(SimpleNamespace(app=app))
    path = "/api/settings/memory/merge-kb"
    with TestClient(app) as client:
        monkeypatch.setattr(auth, "admin_decision", lambda request: "forbidden")
        assert client.put(path, json={"max_pages": 700}).status_code == 403
        assert journal.get("knowledge.max_pages") is None
        monkeypatch.setattr(auth, "admin_decision", lambda request: "ok")
        assert client.put(path, json={"max_pages": True}).status_code == 422
        assert client.put(path, json={"max_pages": 700}).status_code == 200
        assert client.get(path).json()["max_pages"] == 700
