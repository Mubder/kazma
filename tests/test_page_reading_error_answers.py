"""A site's error answer is never a page, and a cached redirect obeys the
destination's current robots.txt.

- A JSON error body (an API's 404) is read as it is for whoever asked for
  it, but a research crawl saved it as a page and counted it fetched, and
  the read cache kept it for fifteen minutes.
- A read that followed A to B was cached under A; once B's robots.txt
  disallowed the page, a second automated read of A still returned B's text.
"""
from __future__ import annotations

import importlib
from types import SimpleNamespace

import httpx
import pytest
from kazma_core import config_store
from kazma_core.tools import web_research as wr
from kazma_core.web_acquire import robots
from kazma_core.web_acquire.result import FetchResult

SEED = "https://api.example/"


def _json_404(url):
    return FetchResult(ok=True, url=url, final_url=url, http_status=404, quality="json",
                       text='{"error": "no such record"}', links_complete=True)


@pytest.fixture
def journal(tmp_path, monkeypatch):
    store = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    monkeypatch.setattr(wr, "_workspace_root", lambda: tmp_path / "workspace")

    async def public(*args, **kwargs):
        return ("93.184.216.34",)

    monkeypatch.setattr("kazma_core.web_acquire.dns_worker.validate_public_url", public)
    yield store
    store.close()


@pytest.mark.asyncio
async def test_a_research_crawl_never_saves_an_error_answer_as_a_page(journal, tmp_path, monkeypatch):
    async def fetch(url, **kwargs):
        return _json_404(url)

    monkeypatch.setattr(wr, "_central_fetch", fetch)
    report = await wr.crawl_site(SEED, max_pages=1, max_depth=0, delay_ms=0, save=True, respect_robots=False)
    assert "status=partial" in report and "(ok=0)" in report
    assert "HTTP 404" in report
    assert not list((tmp_path / "workspace").rglob("*.md"))


@pytest.mark.asyncio
async def test_a_research_crawl_saves_a_page_the_site_served(journal, tmp_path, monkeypatch):
    """The control: the same JSON with HTTP 200 is a page."""
    async def fetch(url, **kwargs):
        return FetchResult(ok=True, url=url, final_url=url, http_status=200, quality="json",
                           text='{"record": "present"}', links_complete=True)

    monkeypatch.setattr(wr, "_central_fetch", fetch)
    report = await wr.crawl_site(SEED, max_pages=1, max_depth=0, delay_ms=0, save=True, respect_robots=False)
    assert "status=completed" in report and "(ok=1)" in report
    assert len(list((tmp_path / "workspace").rglob("*.md"))) == 1


def test_an_error_answer_is_readable_but_not_a_page():
    answer = _json_404(SEED + "x")
    assert answer.ok and not answer.page_ok
    assert "HTTP 404" in answer.legacy_text()  # whoever asked for the API's answer still reads it
    assert FetchResult(ok=True, url=SEED, http_status=200).page_ok
    assert FetchResult(ok=True, url=SEED).page_ok  # a status no backend reported is not an error
    assert not FetchResult(ok=False, url=SEED, http_status=200).page_ok


# ── The read cache ──────────────────────────────────────────────────────────


@pytest.fixture
def robot_http(monkeypatch):
    manager = robots._RobotsManager()
    ru = importlib.import_module("kazma_core.tools.read_url")
    ru.clear_url_cache()
    monkeypatch.setattr(robots, "_MANAGER", manager)
    monkeypatch.setattr("kazma_core.web_acquire.http.validate_url", lambda *a, **k: ("93.184.216.34",))
    monkeypatch.setattr("kazma_core.security.ssrf.validate_url", lambda *a, **k: ("93.184.216.34",))
    original = httpx.AsyncClient
    calls = []

    def install(handler):
        def respond(request):
            calls.append(request)
            result = handler(request)
            result.extensions["network_stream"] = SimpleNamespace(get_extra_info=lambda name: ("93.184.216.34", 443))
            return result
        monkeypatch.setattr("kazma_core.proxy.client.get_scraping_client",
                            lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    yield ru, install, calls
    ru.clear_url_cache()


@pytest.mark.asyncio
async def test_an_error_answer_is_not_kept_in_the_read_cache(robot_http):
    ru, install, calls = robot_http
    install(lambda request: httpx.Response(404) if request.url.path == "/robots.txt" else
            httpx.Response(404, headers={"content-type": "application/json"}, json={"error": "missing"}))
    first = await ru.fetch_result("https://docs.example/record.json", purpose="crawl")
    second = await ru.fetch_result("https://docs.example/record.json", purpose="crawl")
    assert first.ok and first.http_status == 404 and not first.page_ok
    assert not second.cache_hit
    assert [request.url.path for request in calls].count("/record.json") == 2


@pytest.mark.asyncio
async def test_a_cached_redirect_obeys_the_destinations_current_robots_rule(robot_http, monkeypatch):
    ru, install, calls = robot_http
    clock = [100.0]
    monkeypatch.setattr(robots, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def respond(request):
        if request.url.path == "/robots.txt":
            # The page the redirect lands on is disallowed once the rules change.
            return httpx.Response(200, text="User-agent: *\n" + ("Allow: /" if clock[0] < 3600 else "Disallow: /moved"))
        if request.url.path == "/old":
            return httpx.Response(302, headers={"Location": "https://docs.example/moved"})
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"value": 1})

    install(respond)
    first = await ru.fetch_result("https://docs.example/old", purpose="crawl")
    assert first.ok and first.final_url == "https://docs.example/moved"
    clock[0] += 3601  # the robots rules expire and are read again
    again = await ru.fetch_result("https://docs.example/old", purpose="crawl")
    assert not again.ok and again.error_code == "robots_disallowed"


@pytest.mark.asyncio
async def test_a_cached_redirect_is_reused_while_its_destination_is_allowed(robot_http, monkeypatch):
    """The control: the destination still allowed, the cache answers."""
    ru, install, calls = robot_http

    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if request.url.path == "/old":
            return httpx.Response(302, headers={"Location": "https://docs.example/moved"})
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"value": 1})

    install(respond)
    assert (await ru.fetch_result("https://docs.example/old", purpose="crawl")).ok
    again = await ru.fetch_result("https://docs.example/old", purpose="crawl")
    assert again.ok and again.cache_hit
