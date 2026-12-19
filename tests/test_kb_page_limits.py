"""Admission, persistence and ordering of Knowledge Library crawls."""
from __future__ import annotations

import contextlib

import pytest
from kazma_core.stores import knowledge_ingest as ki
from kazma_core.web_acquire import crawl_jobs
from kazma_core.web_acquire.result import AcquisitionError, FetchResult
from tests.test_crawl_preview import SEED as DOCS, _client, _finished, site  # noqa: F401
from tests.test_knowledge_crawl_journal import journal  # noqa: F401

SEED = "https://example.test/"
_real_walk = ki._bfs_discover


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


def _post(client, limit):
    return client.post("/api/kb/ingest", json={
        "library_id": "docs", "url": DOCS, "mode": "site", "scope": "site", "max_pages": limit})


def _complete(client, response):
    assert response.status_code == 200, response.text
    return client.portal.call(_finished, response.json()["job_id"])


def test_selected_limit_survives_refresh_and_cannot_override_install(site, journal):
    journal.set("knowledge.max_pages", 1300, category="knowledge")
    with _client() as client:
        assert client.get("/api/kb/libraries").json()["page_cap"] == 1300
        assert _complete(client, _post(client, 1200))["policy"]["max_pages"] == 1200
        assert site["store"].crawl_page_limit("docs") == 1200
        path = "/api/kb/libraries/docs/refresh"
        assert _complete(client, client.post(path))["policy"]["max_pages"] == 1200
        journal.set("knowledge.max_pages", 2, category="knowledge")
        assert len(_complete(client, client.post(path))["pages"]) == 2
        assert _complete(client, _post(client, 500))["policy"]["max_pages"] == 2
        for bad in (False, -1, 2.5):
            assert _post(client, bad).status_code == 422


def test_admin_only_no_limit_and_refresh(site, journal, monkeypatch):
    from kazma_ui import auth

    journal.set("knowledge.max_pages", 1, category="knowledge")
    with _client() as client:
        monkeypatch.setattr(auth, "admin_decision", lambda request: "forbidden")
        assert _post(client, 0).status_code == 403
        assert not site["admitted"] and not crawl_jobs.inspect_jobs()
        assert not client.get("/api/kb/libraries").json()["can_lift_limit"]
        monkeypatch.setattr(auth, "admin_decision", lambda request: "ok")
        row = _complete(client, _post(client, 0))
        assert row["policy"]["max_pages"] == 0 and len(row["pages"]) > 1
        assert site["store"].crawl_page_limit("docs") == 0
        monkeypatch.setattr(auth, "admin_decision", lambda request: "forbidden")
        assert client.post("/api/kb/libraries/docs/refresh").status_code == 403
        assert len(crawl_jobs.inspect_jobs()) == 1


def test_existing_libraries_inherit_the_limit(tmp_path):
    from kazma_core.stores.knowledge import KnowledgeStore

    db = str(tmp_path / "legacy.db")
    old = KnowledgeStore(db)
    try:
        old.create_library("docs", "Docs")
        old._get_conn().execute("ALTER TABLE knowledge_libraries DROP COLUMN crawl_page_limit")
    finally:
        old.close()
    upgraded = KnowledgeStore(db)
    try:
        assert upgraded.crawl_page_limit("docs") is None
        upgraded.set_crawl_page_limit("docs", 500)
        assert upgraded.crawl_page_limit("docs") == 500
    finally:
        upgraded.close()


def test_continue_uses_the_saved_tail_once(site):
    with _client() as client:
        result = _complete(client, _post(client, 3))
        job_id = result["job_id"]
        url = f"/api/kb/jobs/{job_id}/resume"
        assert client.post(url).status_code == 409
        card = crawl_jobs.projection(job_id)
        assert card["pages_left"] == 4 and card["next_pages"] == 3
        site["sitemap"].clear()  # re-discovery cannot recover these URLs
        for offset, left in [(3, 1), (6, 0)]:
            response = client.post(url, params={"after": offset})
            row = _complete(client, response)
            assert row["job_id"] == job_id and row["library_id"] == "docs"
            assert row.get("pages_left", 0) == left
            assert len(site["fetched"]) == len(set(site["fetched"]))
            assert client.post(url, params={"after": offset}).status_code == 409
        assert len(site["fetched"]) == row["fetched"] == 7
        assert "page_cap" not in row["notes"] and not crawl_jobs.next_pages(row)


@pytest.mark.parametrize("change", ["archived", "deleted", "recreated"])
def test_gone_library_refuses_before_continuation(site, change, monkeypatch):
    from kazma_ui import kb_api

    monkeypatch.setattr(kb_api._ContinuationRefused, "__str__", lambda self: "private diagnostic")
    with _client() as client:
        job_id = _complete(client, _post(client, 2))["job_id"]
        store = site["store"]
        if change == "archived":
            store.archive_library("docs")
        else:
            store.delete_library("docs")
            if change == "recreated":
                store.create_library("docs", "Recreated", seed_url=DOCS)
        before = crawl_jobs.inspect_jobs(job_id)
        refused = client.post(f"/api/kb/jobs/{job_id}/resume?after=2")
        assert refused.status_code in (404, 409)
        if change == "archived":
            assert refused.status_code == 409 and refused.json()["code"] == "resume_refused"
            assert refused.json()["error"] == "This library or crawl is no longer available to continue."
        assert crawl_jobs.inspect_jobs(job_id) == before
        assert len(site["admitted"]) == 1 and len(site["fetched"]) == 2


@pytest.mark.real_features
def test_continuation_checks_the_current_person_and_space(site, journal, monkeypatch):
    from kazma_core.spaces import people, scope
    from tests import _space_matrix

    monkeypatch.setattr(_space_matrix, "get_config_store", lambda: journal)
    monkeypatch.setattr(scope, "_enforced", True)
    with _space_matrix.Matrix() as matrix:
        with matrix.as_a(), _client() as client:
            row = _complete(client, _post(client, 2))
            path = f"/api/kb/jobs/{row['job_id']}/resume?after=2"
        with matrix.as_b(), _client() as client:
            assert client.post(path).status_code == 404
        people.set_tools(matrix.account_a, ["knowledge_ingest_site"], by=scope.OWNER_ACCOUNT_ID)
        with matrix.as_a(), _client() as client:
            assert _post(client, 2).status_code == 403
            refused = client.post(path)
            assert refused.status_code == 409 and refused.json()["code"] == "resume_refused"
            assert len(site["admitted"]) == 1 and len(site["fetched"]) == 2
        people.set_tools(matrix.account_a, [], by=scope.OWNER_ACCOUNT_ID)
        with matrix.as_a(), _client() as client:
            assert len(_complete(client, client.post(path))["pages"]) == 4


def test_link_walk_continues_without_revisiting_the_seed(site, monkeypatch):
    site["sitemap"].clear()
    walked = []

    async def fetch(url, **kwargs):
        discovery = kwargs["purpose"] == "kb_discovery"
        (walked if discovery else site["fetched"]).append(url)
        links = [DOCS + str(i) for i in range(6)] if url == DOCS else []
        return FetchResult(ok=True, url=url, final_url=url, text=f"# {url} " + "article " * 60,
                           links=tuple(links), links_complete=True, http_status=200)

    monkeypatch.setattr(ki, "_bfs_discover", _real_walk)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    with _client() as client:
        job = _complete(client, _post(client, 3))
        assert job["pages_left"] == 4
        for offset in (3, 6):
            job = _complete(client, client.post(f"/api/kb/jobs/{job['job_id']}/resume?after={offset}"))
        assert len(set(walked)) == len(walked) == 7
        assert site["fetched"] == walked


@pytest.mark.parametrize("limit,expected", [(239, 239), (200, 200), (500, 239), (1000, 239), (0, 239)])
def test_english_docs_survive_an_arabic_first_sitemap(site, limit, expected, monkeypatch):
    from kazma_ui import auth

    monkeypatch.setattr(auth, "admin_decision", lambda request: "ok")
    english = [SEED + "docs/" + name for name in
               ["what-is-kazma", "x-auto-reply", "features", "faq"] + [str(n) for n in range(115)]]
    arabic = [url.replace("/docs/", "/ar/docs/") for url in english]
    site["sitemap"] = arabic + english
    # Negative control: sitemap order alone drops the last English articles.
    assert not set(english) <= set(([SEED] + site["sitemap"])[:200])
    with _client() as client:
        row = _complete(client, client.post("/api/kb/ingest", json={
            "library_id": "docs", "url": SEED, "mode": "site", "scope": "site", "max_pages": limit}))
        assert row["fetched"] == expected
        assert row.get("pages_left", 0) == 239 - expected
        assert site["fetched"] == ([SEED] + english + arabic)[:expected]
        assert sum(site["store"].holds_page("docs", url) for url in [SEED] + english + arabic) == expected
        assert all(site["store"].holds_page("docs", url) for url in english)


def test_section_keeps_discovery_order_across_prefixes_in_the_same_language():
    seed = SEED + "book/"
    translated, versioned, local = SEED + "ar/book/", SEED + "stable/book/", seed + "intro"
    pages = [translated, versioned, local]
    assert all(ki._in_scope(seed, page, "tree") for page in pages)
    assert ki._order_urls_seed_first(seed, pages, "tree") == [seed, versioned, local, translated]
    assert ki._order_urls_seed_first(seed, pages, "domain") == [seed, local, versioned, translated]


def test_section_and_locale_are_stable():
    seed = SEED + "ar/docs/intro"
    pages = [SEED + path for path in ("docs/a", "ar/blog", "fr/docs", "ar/docs/z", "ar/docs/a")]
    assert ki._order_urls_seed_first(seed, pages + pages) == [seed, pages[3], pages[4], pages[1], pages[0], pages[2]]
    assert ki._order_urls_seed_first(SEED, [SEED + "pt-BR/a", SEED + "guide"]) == [
        SEED, SEED + "guide", SEED + "pt-BR/a"]


@pytest.mark.asyncio
async def test_link_walk_prioritizes_the_seed_language_before_the_work_cap(monkeypatch):
    seed = SEED + "ar/"
    target = seed + "docs"

    async def fetch(url, **kwargs):
        links = [SEED + "docs/" + str(n) for n in range(12)] + [target] if url == seed else []
        return FetchResult(ok=True, url=url, links=tuple(links), links_complete=True)

    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_kb_max_pages", lambda: 2)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    assert await ki._bfs_discover(seed, "domain") == [seed, target]


def _capped_job(library, tail):
    job = crawl_jobs.start(library, SEED, {"max_pages": 1})
    job.frontier([SEED], remaining=tail)
    job.finish("completed")
    return job.job_id


def test_running_reservations_and_oversized_registry_recovery(journal, monkeypatch):
    monkeypatch.setattr(crawl_jobs, "_MAX_JOB_BYTES", 200_000)
    monkeypatch.setattr(crawl_jobs, "_MAX_BYTES", 600_000)
    tail = [SEED + str(i) + "/" + "x" * 1000 for i in range(120)]
    small = _capped_job("small", [SEED + "a"])
    for n in range(6):
        _capped_job(str(n), tail)
    a = crawl_jobs.start("A", SEED, {"max_pages": 1})
    b = crawl_jobs.start("B", SEED, {"max_pages": 1})
    try:
        rows = crawl_jobs._read()[1]
        assert small in rows
        assert sum(crawl_jobs._check_job_bytes(row) for row in rows.values()
                   if row["status"] != "running") <= 200_000
        for job in (a, b):
            job.frontier([SEED], remaining=tail)
    finally:
        a.finish("completed")
        b.finish("completed")
    # Simulate rows left by the old accounting. A read and a small purge
    # must still succeed while the registry remains above its byte budget.
    monkeypatch.setattr(crawl_jobs, "_MAX_BYTES", 210_000)
    rows = crawl_jobs._read()[1]
    assert sum(map(crawl_jobs._encoded, rows.values())) < 210_000
    assert sum(map(crawl_jobs._check_job_bytes, rows.values())) > 210_000
    crawl_jobs.recover()
    assert crawl_jobs.forget_library("small") == 1
    assert not journal.get(crawl_jobs._job_key(small))


def test_failed_journal_delete_is_owed_and_retried(site, monkeypatch):
    from types import SimpleNamespace

    from kazma_core.stores import knowledge_index, knowledge_lifecycle

    store = site["store"]
    store.create_library("docs", "Docs")
    monkeypatch.setattr(knowledge_index, "get_knowledge_index",
                        lambda: SimpleNamespace(delete_library=store.delete_library))
    old = _capped_job("docs", [SEED + "old"])
    with monkeypatch.context() as patch:
        def unavailable(*args, **kwargs):
            raise OSError("unavailable")

        patch.setattr(crawl_jobs, "forget_library", unavailable)
        result = knowledge_lifecycle.delete_library("docs")
        assert result["deleted"] and not result["complete"] and result["pending"] == ["crawl_jobs"]
        assert not knowledge_lifecycle.delete_library("docs")["complete"]
        assert knowledge_lifecycle.finish_owed_removals(SimpleNamespace(store=store))["owed"]
        assert crawl_jobs.inspect_jobs(old)["remainder"]
    assert knowledge_lifecycle.finish_owed_removals(SimpleNamespace(store=store))["finished"] == 1
    assert not crawl_jobs.inspect_jobs(old) and not store.removals_owed()


@pytest.mark.parametrize("legacy", [False, True])
def test_failed_purge_after_reuse_keeps_only_the_replacement_crawl(site, journal, monkeypatch, legacy):
    from types import SimpleNamespace

    from kazma_core.stores import knowledge_index, knowledge_lifecycle

    async def interrupt():
        async with contextlib.aclosing(ki.ingest_site("docs", DOCS, max_pages=2, scope="domain")) as run:
            async for update in run:
                if update.phase == "discover" and update.discovered:
                    return update.job_id
        raise AssertionError("no frontier")

    store = site["store"]
    store.create_library("docs", "Original", seed_url=DOCS)
    index = SimpleNamespace(store=store, delete_library=store.delete_library)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: index)
    with _client() as client:
        old = client.portal.call(interrupt)
        key = crawl_jobs._job_key(old)
        row = journal.get(key)
        assert row["generation"] == store.library_generation("docs")
        assert len(row["pages"]) == 2 and row["remainder"] and not site["fetched"]
        if legacy:
            row.pop("generation")
            journal.set(key, row, category=crawl_jobs._CATEGORY)

        with monkeypatch.context() as patch:
            def offline(*args, **kwargs):
                raise OSError("journal unavailable")

            patch.setattr(crawl_jobs, "forget_library", offline)
            assert knowledge_lifecycle.delete_library("docs")["pending"] == ["crawl_jobs"]
        assert old in store.removals_owed("docs")[0]["crawl_jobs"]

        seed = SEED + "new/"
        store.create_library("docs", "New", seed_url=seed)
        site["sitemap"] = [seed + str(n) for n in range(5)]
        fresh = _complete(client, client.post("/api/kb/ingest", json={
            "library_id": "docs", "url": seed, "mode": "site", "scope": "site", "max_pages": 2}))
        assert fresh["remainder"] and fresh["generation"] == store.library_generation("docs")
        assert client.post(f"/api/kb/jobs/{old}/resume").status_code == 409
        with monkeypatch.context() as patch:
            # Negative control: a successful no-op cannot acknowledge the debt.
            patch.setattr(crawl_jobs, "forget_library", lambda *args, **kwargs: 0)
            result = knowledge_lifecycle.finish_owed_removals(index)
            assert result["finished"] == 0 and result["owed"] and journal.get(key)
        assert knowledge_lifecycle.finish_owed_removals(index) == {"finished": 1, "owed": []}
        assert not journal.get(key) and not journal.get(crawl_jobs._rev_key(old))
        assert client.post(f"/api/kb/jobs/{old}/resume").status_code == 404
        assert crawl_jobs.inspect_jobs(fresh["job_id"]) == fresh
        _complete(client, client.post(f"/api/kb/jobs/{fresh['job_id']}/resume?after=2"))
        assert len(site["fetched"]) == 4 and all(url.startswith(seed) for url in site["fetched"])


def test_a_delete_closes_the_gap_before_recording_jobs(site):
    store = site["store"]
    store.create_library("docs", "Original", seed_url=DOCS)
    with _client() as client:
        with store.closed_to_documents("docs", store.library_generation("docs")):
            assert _post(client, 2).status_code == 409
            assert not crawl_jobs.inspect_jobs() and not site["fetched"]
        assert _complete(client, _post(client, 2))["generation"] == store.library_generation("docs")


def test_repair_cannot_acknowledge_a_purge_before_the_library_is_gone(site):
    from types import SimpleNamespace

    from kazma_core.stores import knowledge_lifecycle

    store = site["store"]
    index = SimpleNamespace(store=store)
    store.create_library("docs", "Docs")
    generation = store.library_generation("docs")
    job = _capped_job("docs", [SEED + "retained"])
    with store.closed_to_documents("docs", generation):
        store.owe_removal("docs", "crawl_jobs", generation)
        assert knowledge_lifecycle.finish_owed_removals(index)["owed"]
        assert store.removals_owed("docs")
        assert store.delete_library("docs", generation)
    # Simulate exit after the store delete, before its journal cleanup.
    assert knowledge_lifecycle.finish_owed_removals(index)["finished"] == 1
    assert not crawl_jobs.inspect_jobs(job)


def test_space_erase_retries_orphan_frontiers(tmp_path, monkeypatch):
    from kazma_core.spaces import identity, scope, space_data
    from tests._space_world import A, B, own_install

    with own_install(monkeypatch, tmp_path):
        keys = {}
        for space in (A, B):
            identity.create_space(space, created_by=scope.OWNER_ACCOUNT_ID, space_id=space)
            with scope.bind_scope(space, scope.OWNER_ACCOUNT_ID):
                keys[space] = crawl_jobs._job_key(_capped_job(space, [SEED + space]))
        store = crawl_jobs._store()
        held = store.get(keys[B])
        with monkeypatch.context() as patch:
            def offline(*args):
                raise OSError("offline")

            patch.setattr(crawl_jobs, "forget_space", offline)
            with pytest.raises(space_data.SpaceDataRefused):
                space_data.erase_space(A, by=scope.OWNER_ACCOUNT_ID)
            assert A in identity.read_registry()["spaces"] and store.get(keys[A])["remainder"]
        space_data.erase_space(A, by=scope.OWNER_ACCOUNT_ID)
        assert A not in identity.read_registry()["spaces"]
        assert not store.get(keys[A]) and store.get(keys[B]) == held


def test_window_budget_is_independent_of_compressibility(journal, monkeypatch):
    import random
    import string

    rng = random.Random(11)
    urls = [SEED + str(n) + "/" + "".join(rng.choices(string.ascii_letters, k=5560))
            if n < 64 else SEED + str(n) + "/" + "z" * 4100 for n in range(900)]
    job = crawl_jobs.start("docs", SEED, {"max_pages": len(urls)})
    try:
        with pytest.raises(AcquisitionError):
            job.frontier([url + "x" * 500 for url in urls])
        job.frontier(urls)
        for url in urls[:65]:
            assert job.begin_page(url)
            job.end_page(url, digest="0123456789abcdef")
        raw = journal.get(crawl_jobs._job_key(job.job_id))
        assert crawl_jobs._encoded(raw) + sum(b[0] for b in raw["page_blocks"]) > crawl_jobs._MAX_JOB_BYTES
        assert crawl_jobs._check_job_bytes(raw) <= crawl_jobs._MAX_JOB_BYTES
        # A packed representation that costs too much must keep the plain frontier.
        real = crawl_jobs._pack_list
        monkeypatch.setattr(crawl_jobs, "_pack_list", lambda items: [real(items)[0], "a" * 2_100_000])
        assert job.begin_page(urls[128])
        assert "page_blocks" not in journal.get(crawl_jobs._job_key(job.job_id))
        assert [p["url"] for p in job.read()["pages"]] == urls
    finally:
        job.finish("interrupted")


def test_a_redirect_only_batch_consumes_its_identifier(site, monkeypatch):
    site["sitemap"].clear()
    walked = []
    alias, later, last = [DOCS + part for part in ("alias", "later", "last")]

    async def fetch(url, **kwargs):
        if kwargs["purpose"] == "kb_discovery":
            walked.append(url)
        return FetchResult(ok=True, url=url, final_url=DOCS if url == alias else url,
                           text=f"# {url} " + "article " * 60, http_status=200,
                           links=(alias, later, last) if url == DOCS else (), links_complete=True)

    monkeypatch.setattr(ki, "_bfs_discover", _real_walk)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    with _client() as client:
        first = _complete(client, _post(client, 1))
        path = f"/api/kb/jobs/{first['job_id']}/resume"
        old = crawl_jobs.next_pages(first)["after"]
        second = _complete(client, client.post(path, params={"after": old}))
        assert second["pages"] == first["pages"]
        new = crawl_jobs.next_pages(second)["after"]
        assert new > old
        assert client.post(path, params={"after": old}).status_code == 409
        assert walked == [DOCS, alias]
        third = _complete(client, client.post(path, params={"after": new}))
        assert walked == [DOCS, alias, later]
        assert crawl_jobs.next_pages(third)["after"] > new


@pytest.mark.parametrize("at", ["seed", "discovery", "fetch"])
def test_archive_during_continuation_leaves_work_for_unarchive(site, monkeypatch, at):
    import asyncio

    store = site["store"]
    with _client() as client:
        first = _complete(client, _post(client, 2))
        path = f"/api/kb/jobs/{first['job_id']}/resume"
        original = crawl_jobs._CrawlJob.progress

        def progress(job, update):
            original(job, update)
            if update.phase == ("discover" if at == "discovery" else "fetch"):
                assert store.archive_library("docs")

        async def archive(seed):
            assert await asyncio.to_thread(store.archive_library, "docs")

        with monkeypatch.context() as patch:
            if at == "seed":
                patch.setattr(ki, "_admit_public_seed", archive)
            else:
                patch.setattr(crawl_jobs._CrawlJob, "progress", progress)
            response = client.post(path, params={"after": 2})
            if at == "seed":
                assert response.status_code == 409
                assert crawl_jobs.inspect_jobs(first["job_id"]) == first
            else:
                paused = _complete(client, response)
                assert paused["status"] == "interrupted"
                assert all(p["status"] == "pending" for p in paused["pages"][2:])
                assert client.post(path).status_code == 409
            assert len(site["fetched"]) == 2
        assert store.archive_library("docs", False)
        resumed = _complete(client, client.post(path, params={"after": 2} if at == "seed" else {}))
        assert resumed["fetched"] == len(set(site["fetched"])) == 4


@pytest.mark.parametrize("source", ["yaml", "memory", "bundle", "legacy"])
@pytest.mark.parametrize("key,bad,good", [
    ("knowledge.max_pages", 0, 241), ("knowledge.max_pages", 10001, 900),
    ("agent.max_iterations", 101, 17),
])
def test_imports_apply_the_settings_rules(source, key, bad, good, journal, tmp_path, caplog):
    import json
    from types import SimpleNamespace

    import yaml
    from kazma_core.config_store import _InMemoryStore
    from kazma_core.migration import importer

    store = _InMemoryStore(writable=True) if source == "memory" else journal
    store.set(key, 11)
    errors = []

    def load(value):
        group, name = key.split(".")
        data = yaml.safe_dump({group: {name: value}, "agent.language": "ar"})
        if source in {"yaml", "memory"}:
            return store.import_yaml(data)
        if source == "legacy":
            (tmp_path / "config.yaml").write_text(data, encoding="utf-8")
        else:
            path = tmp_path / importer._SETTINGS_ROWS
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps([{"key": key, "value": value}, {"key": "agent.language", "value": "ar"}]))
        importer._restore_settings(tmp_path, SimpleNamespace(has_file=lambda *_: False),
                                   SimpleNamespace(error=errors.append), lambda *_: None)

    load(bad)
    assert store.get(key) == 11 and store.get("agent.language") == "ar"
    assert key in (caplog.text if source in {"yaml", "memory"} else str(errors))
    errors.clear()
    load(good)
    assert store.get(key) == good and not errors


def test_damaged_limit_is_repairable_but_does_not_authorize_a_crawl(site, journal, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth
    from kazma_ui.routes_direct.settings import register_settings_routes

    app = FastAPI()
    register_settings_routes(SimpleNamespace(app=app))
    monkeypatch.setattr(auth, "admin_decision", lambda request: "ok")
    path = "/api/settings/memory/merge-kb"
    # Control for the old importer, which wrote an unchecked row directly.
    journal.batch_set([("knowledge.max_pages", 0, "knowledge")])
    with _client() as client, TestClient(app) as settings:
        listing = client.get("/api/kb/libraries")
        assert listing.status_code == 200 and listing.json()["page_cap"] is None
        assert _post(client, 1).status_code == 409 and not site["admitted"]
        assert settings.get(path).json()["max_pages"] is None
        assert settings.put(path, json={"max_pages": 7}).status_code == 200
        assert client.get("/api/kb/libraries").json()["page_cap"] == 7
        assert _complete(client, _post(client, 7))["fetched"] == 7


def test_smart_search_needs_a_switch_on_import_and_in_settings(journal, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.settings_validation import validate_import_rows
    from kazma_core.stores.knowledge_index import KB_SMART_SEARCH_KEY, kb_smart_search_enabled
    from kazma_ui.routes_direct.settings import register_settings_routes

    key = KB_SMART_SEARCH_KEY
    monkeypatch.delenv("KAZMA_KB_SMART_SEARCH", raising=False)
    bad = {"value": False}
    refused = []
    items = [(key, bad, "knowledge"), (key + ".value", False, "knowledge"), (key, True, "knowledge")]
    assert validate_import_rows(items, refused.append) == [items[-1]]
    assert refused == [key, key]
    journal.batch_set([items[0]])  # a row stored before validation
    app = FastAPI()
    register_settings_routes(SimpleNamespace(app=app))
    path = "/api/settings/memory/merge-kb"
    with TestClient(app) as client:
        assert not kb_smart_search_enabled() and not client.get(path).json()["smart_search"]
        assert client.put(path, json={"smart_search": bad}).status_code == 422
        assert client.put(path, json={"smart_search": True}).status_code == 200
        assert kb_smart_search_enabled() and client.get(path).json()["smart_search"]


@pytest.mark.parametrize("channel", ["page", "chat"])
@pytest.mark.parametrize("choice", [None, 2])
def test_only_an_explicit_choice_pins_a_limit(site, journal, monkeypatch, channel, choice):
    from kazma_core.security import platform_rbac
    from tests.test_kb_gateway_commands import _say, commands

    async def reply(*args):
        pass

    monkeypatch.setattr(commands, "_send_model_reply", reply)
    monkeypatch.setattr(platform_rbac, "_load_users_from_store", lambda: [])
    journal.set("knowledge.max_pages", 2, category="knowledge")
    store = site["store"]
    store.create_library("docs", "Docs", seed_url=DOCS)
    with _client() as client:
        def crawl(limit):
            if channel == "chat":
                suffix = "" if limit is None else f" {limit}"
                assert _say(f"/kb crawl docs {DOCS}{suffix}")
            else:
                request = dict(library_id="docs", url=DOCS, mode="site", scope="site")
                if limit is not None:
                    request["max_pages"] = limit
                _complete(client, client.post("/api/kb/ingest", json=request))

        crawl(choice)
        assert store.crawl_page_limit("docs") == choice
        assert len(site["fetched"]) == 2
        journal.set("knowledge.max_pages", 5, category="knowledge")
        if channel == "chat":
            assert _say("/kb refresh docs")
        else:
            _complete(client, client.post("/api/kb/libraries/docs/refresh"))
        assert len(site["fetched"]) == 2 + (choice or 5)
        crawl(None)
        assert store.crawl_page_limit("docs") == choice
