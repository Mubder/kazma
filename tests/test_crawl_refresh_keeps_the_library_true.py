"""A refresh leaves the library saying what the site says now.

Four ways a refresh left old or unchecked text behind:

- A page whose text became another page's (or that now redirects to another
  page) was skipped as a duplicate or as "already stored", and its old text
  stayed searchable under its own address.
- The pages a refresh asks the site for again were always the same oldest
  ones: a removed page past them was never asked about.
- Those pages came on top of the owner's page cap.
- A page the site removed whose removal failed in the store was recorded as
  kept out by a rule, and the crawl ended completed.
"""
from __future__ import annotations

import contextlib
import sqlite3

import pytest
from kazma_core import config_store
from kazma_core.web_acquire import crawl_jobs
from kazma_core.web_acquire.result import FetchResult

SEED = "https://docs.example.test/"
A, B, C = SEED + "a", SEED + "b", SEED + "c"
_WORDS = {"a": "aardvarkian", "b": "zebracorn", "c": "capybarish"}


@pytest.fixture
def journal(tmp_path, monkeypatch):
    store = config_store.ConfigStore(str(tmp_path / "journal.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    yield store
    store.close()


def _text(word):
    return f"# Page {word}\n\n" + f"The {word} chapter explains its topic. " * 12


def _page(url):
    word = _WORDS.get(url.rsplit("/", 1)[-1], url.rsplit("/", 1)[-1])
    return FetchResult(ok=True, url=url, final_url=url, http_status=200, text=_text(word))


def _status(code):
    def answer(url):
        return FetchResult(ok=False, url=url, error=f"HTTP {code} for {url}", error_code="http_error",
                           http_status=code)
    return answer


class _Site:
    def __init__(self):
        self.answers = {A: _page, B: _page, C: _page}
        self.listed = [A, B, C]
        self.asked: list[str] = []


@pytest.fixture
def site(tmp_path, monkeypatch):
    import kazma_core.security.ssrf as ssrf
    from kazma_core.stores import knowledge_ingest as ki
    from kazma_core.stores.knowledge import KnowledgeStore
    from kazma_core.stores.knowledge_index import KnowledgeIndex

    store = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    store.create_library("docs", "Docs", seed_url=SEED)
    index = KnowledgeIndex(store)
    deleted_vectors: list[str] = []

    class _Vectors:
        available = True
        identity = "fixture"

        def delete_many(self, ids):
            deleted_vectors.extend(ids)

        def index_many(self, docs):
            return len(docs)  # the store's contract: how many it made

    index._vector_store_for = lambda _lib: _Vectors()  # type: ignore[method-assign]
    index._chunk_vector_metadata = lambda *a, **k: {}  # type: ignore[method-assign]
    the_site = _Site()
    the_site.store, the_site.index, the_site.deleted_vectors = store, index, deleted_vectors
    the_site.copies = tmp_path / "provenance" / "docs"

    async def fetch(url, **kwargs):
        the_site.asked.append(url)
        answer = the_site.answers.get(url, _page)
        return answer(url)

    async def discover(*a, **k):
        return list(the_site.listed)

    monkeypatch.setattr(ssrf, "validate_url", lambda *a, **k: ())
    monkeypatch.setattr(ki, "kb_discover_pages", discover)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_kb_delay_ms", lambda: 0)
    monkeypatch.setattr(ki, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: index)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    monkeypatch.setattr(ki, "_provenance_dir", lambda library: tmp_path / "provenance" / library)
    yield the_site
    store.close()


async def _crawl(site, kind, job_id):
    from kazma_core.stores import knowledge_ingest as ki

    site.asked.clear()
    prepared = await ki._prepare_ingest_site("docs", SEED, job_id=job_id)
    await crawl_jobs.call(prepared[0].update, lambda row: row.update(kind=kind))
    async for _ in ki.ingest_site("docs", SEED, job_id=job_id, _prepared=prepared):
        pass
    return crawl_jobs.projection(job_id)


def _finds(site, word):
    return bool(site.store.fts_search(word, "docs"))


def _outcomes(projection):
    return {page["url"]: (page["outcome"], page["reason"]) for page in projection["pages"]}


# ── A page whose text now lives under another address ───────────────────────


@pytest.mark.asyncio
async def test_a_page_whose_text_became_another_pages_loses_its_old_text(journal, site):
    await _crawl(site, "site", "first")
    assert _finds(site, "zebracorn")
    # The site rewrites B to say what A says: the same text under two addresses.
    site.answers[B] = lambda url: FetchResult(ok=True, url=url, final_url=url, http_status=200,
                                              text=_text("aardvarkian"))
    projection = await _crawl(site, "refresh", "refresh-1")
    assert _outcomes(projection)[B] == ("excluded", "duplicate")
    # B's old answer is no longer searchable: its text lives under A only.
    assert not _finds(site, "zebracorn") and _finds(site, "aardvarkian")
    assert sorted(site.store.list_source_urls("docs")) == [A, C]
    assert site.deleted_vectors  # its meaning vectors went too
    assert len(list(site.copies.iterdir())) == 2  # and its fetched copy


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [A, SEED + "d"], ids=["already-stored", "new-page"])
async def test_a_page_that_now_redirects_loses_its_old_text(journal, site, target):
    await _crawl(site, "site", "first")
    # B now redirects: to A, stored earlier in the same refresh, or to a new page.
    site.answers[B] = lambda url: FetchResult(ok=True, url=url, final_url=target, http_status=200,
                                              text=_text("aardvarkian" if target == A else "dodoesque"))
    await _crawl(site, "refresh", "refresh-1")
    assert not _finds(site, "zebracorn")
    assert B not in site.store.list_source_urls("docs")
    assert target in site.store.list_source_urls("docs")


@pytest.mark.asyncio
async def test_a_duplicate_found_in_one_crawl_keeps_the_page_it_duplicates(journal, site):
    """The text is kept once: only the page that duplicates loses its rows,
    never the page whose text it repeats."""
    site.answers[B] = lambda url: FetchResult(ok=True, url=url, final_url=url, http_status=200,
                                              text=_text("aardvarkian"))
    await _crawl(site, "site", "first")
    assert sorted(site.store.list_source_urls("docs")) == [A, C] and _finds(site, "aardvarkian")


# ── The page that holds the text is never the one taken out ─────────────────


async def _stop_before(job_id, url, *, kind="site"):
    """Run a crawl and stop it just before it asks for *url* (a Stop)."""
    from kazma_core.stores import knowledge_ingest as ki

    prepared = await ki._prepare_ingest_site("docs", SEED, job_id=job_id)
    await crawl_jobs.call(prepared[0].update, lambda row: row.update(kind=kind))
    async with contextlib.aclosing(ki.ingest_site("docs", SEED, job_id=job_id, _prepared=prepared)) as stream:
        async for step in stream:
            if step.phase == "fetch" and step.current_url == url:
                break
    assert crawl_jobs.inspect_jobs(job_id)["status"] == "interrupted"


async def _resume(job_id):
    from kazma_core.stores import knowledge_ingest as ki

    async for _ in ki.ingest_site("docs", SEED, job_id=job_id, resume=True):
        pass
    return crawl_jobs.projection(job_id)


def _redirects(target, word):
    return lambda url: FetchResult(ok=True, url=url, final_url=target, http_status=200, text=_text(word))


def test_a_page_is_never_retired_for_a_keeper_the_library_does_not_hold(site):
    """The store checks the page now holding the text in the same
    transaction that takes the old address out."""
    from kazma_core.stores import knowledge_ingest as ki

    _hold(site, [B])
    refused = site.store.retire_page("docs", B, keeper=A)  # A was never stored
    assert refused["outcome"] == "keeper_missing" and B in site.store.list_source_urls("docs")
    assert site.store.retire_page("docs", B, keeper=B)["outcome"] == "keeper_missing"
    ki._store_page(site.index, "docs", A, _text("aardvarkian"))
    taken = site.store.retire_page("docs", B, keeper=A)  # the control: A holds it now
    assert taken["outcome"] == "retired" and B not in site.store.list_source_urls("docs")


@pytest.mark.asyncio
@pytest.mark.parametrize("journaled", [True, False], ids=["stored-address-journaled", "older-journal"])
async def test_a_resumed_crawl_keeps_the_page_a_redirect_stored(journal, site, journaled):
    """A redirected to B and was stored as B; the crawl stopped before B.
    The resume finds B's text and must keep B: it is the only page holding
    it. An older journal does not name where A's text went; the keeper is
    checked when retiring, and B is stored instead of taken out."""
    from kazma_core.stores import knowledge_ingest as ki

    site.listed = [A, B]
    site.answers[A] = _redirects(B, "zebracorn")
    await _stop_before("moving", B)
    assert _finds(site, "zebracorn") and site.store.list_source_urls("docs") == [B]
    if not journaled:
        crawl_jobs._mutate_job("moving", lambda row: [page.pop("stored_as", None) for page in row["pages"]])
    projection = await _resume("moving")
    assert _finds(site, "zebracorn") and site.store.list_source_urls("docs") == [B]
    assert ki._provenance_file("docs", B).exists()
    assert _outcomes(projection)[B][0] != "failed"


@pytest.mark.asyncio
async def test_a_resumed_refresh_still_takes_out_a_true_duplicate(journal, site):
    """The control: when the page holding the text is held, a page that
    now says the same is taken out on Resume as in one run."""
    await _crawl(site, "site", "first")
    site.answers[B] = lambda url: FetchResult(ok=True, url=url, final_url=url, http_status=200,
                                              text=_text("aardvarkian"))
    await _stop_before("refresh-1", B, kind="refresh")
    projection = await _resume("refresh-1")
    assert _outcomes(projection)[B] == ("excluded", "duplicate")
    assert not _finds(site, "zebracorn") and _finds(site, "aardvarkian")
    assert sorted(site.store.list_source_urls("docs")) == [A, C]


@pytest.mark.asyncio
async def test_a_crawl_never_writes_into_a_library_made_again_under_its_id(journal, site, monkeypatch):
    """Deleted and made again between two pages: the crawl stops; the new
    library keeps its own page and gets nothing of the old crawl's."""
    from kazma_core.stores import knowledge_ingest as ki

    real = ki._store_page

    def then_made_again(index, library_id, url, *a, **k):
        answer = real(index, library_id, url, *a, **k)
        if url == A:
            monkeypatch.setattr(ki, "_store_page", real)
            site.store.delete_library("docs")
            site.store.create_library("docs", "Docs", seed_url=SEED)
            real(site.index, "docs", C, _text("larkspur"))
        return answer

    monkeypatch.setattr(ki, "_store_page", then_made_again)
    site.listed = [A, B]
    projection = await _crawl(site, "site", "first")
    assert B not in site.asked
    assert site.store.list_source_urls("docs") == [C] and _finds(site, "larkspur")
    assert projection["acquisition"]["status"] in ("failed", "partial")


@pytest.mark.asyncio
async def test_a_redirect_cleanup_never_takes_a_page_from_a_library_made_again(journal, site, monkeypatch):
    """A redirected to B. Between storing B and taking A's old text out, the
    library was deleted and made again, with its own A and B: A's
    retirement is for the old library and touches nothing of the new, even
    though the new one holds a B too."""
    from kazma_core.stores import knowledge_ingest as ki

    real = ki._store_page

    def then_made_again(index, library_id, url, *a, **k):
        answer = real(index, library_id, url, *a, **k)
        monkeypatch.setattr(ki, "_store_page", real)
        site.store.delete_library("docs")
        site.store.create_library("docs", "Docs", seed_url=SEED)
        real(site.index, "docs", A, _text("larkspur"))
        real(site.index, "docs", B, _text("bluebell"))
        return answer

    monkeypatch.setattr(ki, "_store_page", then_made_again)
    site.listed = [A]
    site.answers[A] = _redirects(B, "zebracorn")
    await _crawl(site, "site", "first")
    assert sorted(site.store.list_source_urls("docs")) == [A, B] and _finds(site, "larkspur")


# ── Which stored pages a refresh asks about ─────────────────────────────────


def _hold(site, urls):
    """Pages the library holds, oldest first, outside the current sitemap."""
    from kazma_core.stores import knowledge_ingest as ki

    for url in urls:
        ki._store_page(site.index, "docs", url, _text(url.rsplit("/", 1)[-1]).strip())


def _let_the_clock_move():
    """Until a later time can be told from now: Windows' clock moves in steps
    of up to 16 ms, and pages stored and asked about within one step tie (by
    address), so "least recently asked" would not say which came first."""
    from datetime import UTC, datetime

    before = datetime.now(UTC)
    while datetime.now(UTC) <= before:
        pass


@pytest.mark.asyncio
async def test_each_refresh_asks_about_the_pages_it_asked_about_least_recently(journal, site, monkeypatch):
    from kazma_core.stores import knowledge_ingest as ki

    monkeypatch.setattr(ki, "_REVISIT_MAX", 3)
    held = [SEED + f"held-{n}" for n in range(4)]
    _hold(site, held)
    site.listed = [A]
    # The newest held page is gone; the three older ones answer as before.
    site.answers[held[-1]] = _status(410)
    await _crawl(site, "refresh", "refresh-1")
    assert sorted(set(site.asked) - {A}) == held[:3]
    await _crawl(site, "refresh", "refresh-2")
    assert held[-1] in site.asked  # the window moved on
    assert held[-1] not in site.store.list_source_urls("docs")


@pytest.mark.asyncio
async def test_pages_waiting_to_be_confirmed_gone_never_take_the_whole_window(journal, site, monkeypatch):
    from kazma_core.stores import knowledge_ingest as ki

    monkeypatch.setattr(ki, "_REVISIT_MAX", 4)
    missing = [SEED + f"missing-{n}" for n in range(6)]
    others = [SEED + f"other-{n}" for n in range(2)]
    _hold(site, missing + others)
    _let_the_clock_move()
    for url in missing:
        site.store.page_gone("docs", url, 404)  # each waits for its confirming visit
    site.listed = [A]
    await _crawl(site, "refresh", "refresh-1")
    assert set(others) <= set(site.asked)  # never-checked pages get their share


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [1, 2, 3, 4])
async def test_every_held_page_is_asked_within_the_bound_whatever_the_cap(journal, site, monkeypatch, cap):
    """Discovery fills a small cap every time. A quarter of the cap a refresh
    still goes, on average, to the held pages discovery did not keep (one
    refresh in four at a cap of one), least recently asked first: each of
    H such pages is asked within ceil(4 * H / cap) refreshes."""
    import math

    _hold(site, [B, C])
    site.listed = [A] + [SEED + f"new-{n}" for n in range(cap - 1)]
    site.answers[B] = _status(404)  # recorded, and waits for a later crawl to confirm it
    site.answers[C] = _status(410)
    monkeypatch.setenv("KAZMA_KB_MAX_PAGES", str(cap))
    rounds = []
    for n in range(math.ceil(4 * 2 / cap)):
        await _crawl(site, "refresh", f"refresh-{n}")
        assert len(site.asked) <= cap  # the owner's cap is the crawl's total, every time
        rounds.append(list(site.asked))
    asked = {url for row in rounds for url in row}
    assert {B, C} <= asked
    assert C not in site.store.list_source_urls("docs")
    assert A in asked  # the control: discovery's pages still get their turns


@pytest.mark.asyncio
async def test_a_page_whose_removal_keeps_failing_never_holds_the_only_slot(journal, site, monkeypatch):
    """A removal the store keeps refusing is asked about again in its turn
    (never forgotten), and never takes the one slot from every other page."""
    from kazma_core.stores import knowledge_ingest as ki

    _hold(site, [B, C])
    site.listed = [A] + [SEED + f"new-{n}" for n in range(3)]
    site.answers[B] = _status(410)

    def refused(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ki, "_REMOVAL_RETRY_WAITS", (0, 0))
    monkeypatch.setattr(site.store, "page_gone", refused)
    monkeypatch.setenv("KAZMA_KB_MAX_PAGES", "4")  # one slot a refresh for held pages
    rounds = []
    for n in range(3):
        projection = await _crawl(site, "refresh", f"refresh-{n}")
        rounds.append([url for url in site.asked if url in (B, C)])
        if B in site.asked:
            assert _outcomes(projection)[B] == ("failed", "removal_failed")
    assert rounds == [[B], [C], [B]]  # C gets its turn; B is tried again in its own


@pytest.mark.asyncio
async def test_a_removal_due_for_confirmation_comes_before_the_least_recently_asked(journal, site, monkeypatch):
    """Half the slots, rounded down, go first to pages whose 404 a crawl can
    now confirm: their old text leaves without waiting for a whole round."""
    from datetime import UTC, datetime, timedelta

    from kazma_core.stores import knowledge_ingest as ki

    monkeypatch.setattr(ki, "_REVISIT_MAX", 2)
    others = [SEED + "older-1", SEED + "older-2"]
    _hold(site, others + [B])
    site.store.page_gone("docs", B, 404, now=datetime.now(UTC) - timedelta(hours=2))
    site.store.mark_checked("docs", B)  # asked most recently of the three
    site.answers[B] = _status(404)
    site.listed = [A]
    await _crawl(site, "refresh", "refresh-1")
    assert B in site.asked and others[0] in site.asked and others[1] not in site.asked
    assert B not in site.store.list_source_urls("docs")  # confirmed gone


@pytest.mark.asyncio
async def test_a_refresh_keeps_to_the_page_cap(journal, site, monkeypatch):
    _hold(site, [SEED + f"held-{n}" for n in range(5)])
    site.listed = [A]
    monkeypatch.setenv("KAZMA_KB_MAX_PAGES", "1")
    projection = await _crawl(site, "refresh", "refresh-1")
    assert site.asked == [A]
    assert len(projection["pages"]) == 1


@pytest.mark.asyncio
async def test_a_refresh_shares_its_page_cap_with_the_pages_it_checks(journal, site, monkeypatch):
    held = [SEED + f"held-{n}" for n in range(30)]
    _hold(site, held)
    site.listed = [A, B, C] + [SEED + f"new-{n}" for n in range(30)]
    monkeypatch.setenv("KAZMA_KB_MAX_PAGES", "20")
    projection = await _crawl(site, "refresh", "refresh-1")
    assert len(site.asked) == 20
    assert set(site.asked) & set(held)  # some of the cap still goes to checking held pages
    assert "page_cap" in projection["notes"]


# ── A removal that failed ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_removal_the_store_refused_is_a_failed_page_not_an_exclusion(journal, site, monkeypatch):
    await _crawl(site, "site", "first")
    site.answers[B] = _status(410)

    from kazma_core.stores import knowledge_ingest as ki

    tries = []

    def refused(*a, **k):
        tries.append(a)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ki, "_REMOVAL_RETRY_WAITS", (0, 0))
    monkeypatch.setattr(site.store, "page_gone", refused)
    projection = await _crawl(site, "refresh", "refresh-1")
    assert len(tries) == 3 and site.asked.count(B) == 1  # tried again, the site asked once
    outcome, reason = _outcomes(projection)[B]
    assert outcome == "failed" and reason == "removal_failed"
    assert projection["acquisition"]["status"] == "partial"
    assert _finds(site, "zebracorn")  # still there, and said so


@pytest.mark.asyncio
async def test_a_removal_refused_once_is_tried_again_without_asking_the_site(journal, site, monkeypatch):
    from kazma_core.stores import knowledge_ingest as ki

    await _crawl(site, "site", "first")
    site.answers[B] = _status(410)
    real, tries = site.store.page_gone, []

    def locked_once(*a, **k):
        tries.append(a)
        if len(tries) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)

    monkeypatch.setattr(ki, "_REMOVAL_RETRY_WAITS", (0, 0))
    monkeypatch.setattr(site.store, "page_gone", locked_once)
    projection = await _crawl(site, "refresh", "refresh-1")
    assert _outcomes(projection)[B] == ("removed", "removed") and site.asked.count(B) == 1
    assert not _finds(site, "zebracorn")


@pytest.mark.asyncio
@pytest.mark.parametrize("swept", [True, False], ids=["swept", "control-without-the-sweep"])
async def test_a_fetched_copy_whose_deletion_failed_goes_at_the_end_of_the_crawl(journal, site, monkeypatch, swept):
    from kazma_core.stores import knowledge_ingest as ki

    await _crawl(site, "site", "first")
    site.answers[B] = _status(410)
    copy = ki._provenance_file("docs", B)
    monkeypatch.setattr(ki, "_drop_provenance", lambda *a: None)  # its deletion fails
    if not swept:
        monkeypatch.setattr(ki, "_sweep_orphan_copies", lambda *a: 0)
    await _crawl(site, "refresh", "refresh-1")
    assert B not in site.store.list_source_urls("docs")
    assert copy.exists() is not swept
    assert ki._provenance_file("docs", A).exists()  # a page the library holds keeps its copy


@pytest.mark.asyncio
async def test_a_single_page_add_that_redirects_loses_the_old_address_text(journal, site):
    from kazma_core.stores import knowledge_ingest as ki

    await _crawl(site, "site", "first")
    target = SEED + "d"
    site.answers[B] = lambda url: FetchResult(ok=True, url=url, final_url=target, http_status=200,
                                              text=_text("dodoesque"))
    result = await ki.ingest_url("docs", B)
    assert result.pages_fetched == 1 and not result.errors
    assert B not in site.store.list_source_urls("docs") and not _finds(site, "zebracorn")
    assert target in site.store.list_source_urls("docs")


@pytest.mark.asyncio
async def test_a_single_page_add_never_takes_a_page_from_a_library_made_again(journal, site, monkeypatch):
    """The add's redirect cleanup is for the library the page went into: made
    again meanwhile, with its own B, the new library keeps it and the add
    says the page was not stored."""
    from kazma_core.stores import knowledge_ingest as ki

    await _crawl(site, "site", "first")
    target = SEED + "d"
    site.answers[B] = _redirects(target, "dodoesque")
    real = ki._store_page

    def then_made_again(index, library_id, url, *a, **k):
        answer = real(index, library_id, url, *a, **k)
        monkeypatch.setattr(ki, "_store_page", real)
        site.store.delete_library("docs")
        site.store.create_library("docs", "Docs", seed_url=SEED)
        real(site.index, "docs", B, _text("larkspur"))
        real(site.index, "docs", target, _text("bluebell"))
        return answer

    monkeypatch.setattr(ki, "_store_page", then_made_again)
    result = await ki.ingest_url("docs", B)
    assert result.pages_failed == 1 and result.errors and "not stored" in result.errors[0]
    assert sorted(site.store.list_source_urls("docs")) == [B, target] and _finds(site, "larkspur")
