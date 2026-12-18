"""Local scale experiment. Run explicitly with wt_pytest.py tests/_kb_page_scale.py -s --timeout=0."""
from __future__ import annotations

import asyncio
import contextlib
import json
import statistics
import time
from urllib.parse import urlsplit

import httpx
import psutil
import pytest
from kazma_core import config_store
from kazma_core.stores import knowledge_ingest as ki
from kazma_core.stores.knowledge import KnowledgeStore
from kazma_core.stores.knowledge_index import KnowledgeIndex
from kazma_core.web_acquire import crawl_jobs, dns_worker
from kazma_core.web_acquire.result import AcquisitionError, FetchResult

SEED = "https://example.test/"


@pytest.mark.parametrize("delay", [0, 300])
@pytest.mark.parametrize("size", [5000, 10000, 1000])
@pytest.mark.parametrize("source", ["map", "walk"])
@pytest.mark.asyncio
async def test_scale(tmp_path, monkeypatch, size, delay, source):
    """Use a private HTTP server, real checkpoint CAS, SQLite publication and FTS."""
    journal = await asyncio.to_thread(config_store.ConfigStore, str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: journal)
    store = await asyncio.to_thread(KnowledgeStore, str(tmp_path / "library.db"))
    await asyncio.to_thread(store.create_library, "docs", "Docs", seed_url=SEED)
    index = await asyncio.to_thread(KnowledgeIndex, store)
    index._vector_store_for = lambda *_: type("V", (), {"available": False})()
    urls = [SEED] + [SEED + str(i) for i in range(1, size)]
    visits = 0
    samples = []
    process = psutil.Process()
    rss = [process.memory_info().rss]
    peak_bytes = 0
    original = crawl_jobs._mutate_job
    batch = journal.batch_set

    def record(items, **kw):
        nonlocal peak_bytes
        peak_bytes = max(peak_bytes, crawl_jobs._encoded(items[0][1]))
        return batch(items, **kw)

    def measure(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            samples.append((time.perf_counter() - start) * 1000)
            if len(samples) % 25 == 0:
                rss.append(process.memory_info().rss)

    async def serve(reader, writer):
        try:
            while True:
                request = await reader.readuntil(b"\r\n\r\n")
                path = request.split()[1].decode()
                if path == "/map":
                    data = urls if source == "map" else []
                else:
                    n = int(path[1:] or 0)
                    data = [f"# Article {n}\n\n" + "Local test article with unique body. " * 12,
                            urls[1000*n+1:1000*n+1001]]
                body = json.dumps(data).encode()
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def admit(*args, **kw):
        return None

    async def maps(*args, **kw):
        docs = ki._SitemapDocuments()
        docs.pages.extend((await client.get("/map")).json())
        return docs

    async def fetch(url, **kw):
        nonlocal visits
        visits += int(kw["purpose"] == "kb_discovery")
        text, links = (await client.get(urlsplit(url).path)).json()
        return FetchResult(ok=True, url=url, final_url=url, text=text, links=tuple(links),
                           http_status=200, links_complete=True)

    monkeypatch.setattr(journal, "batch_set", record)
    monkeypatch.setattr(crawl_jobs, "_mutate_job", measure)
    monkeypatch.setattr(ki, "_knowledge_store", lambda: store)
    monkeypatch.setattr(ki, "_knowledge_index", lambda: index)
    monkeypatch.setattr(ki, "_admit_public_seed", admit)
    monkeypatch.setattr(dns_worker, "validate_public_url", admit)
    monkeypatch.setattr(ki, "_web_fetch_text", fetch)
    monkeypatch.setattr(ki, "_llms_txt_discover", admit)
    monkeypatch.setattr(ki, "_fetch_sitemaps", maps)
    monkeypatch.setattr(ki, "_pw_browser_scope", contextlib.nullcontext)
    monkeypatch.setattr(ki, "_kb_max_pages", lambda: size)
    monkeypatch.setattr(ki, "_kb_delay_ms", lambda: delay)
    monkeypatch.setattr(ki, "_save_provenance", lambda *args: None)
    monkeypatch.setattr(ki, "_sweep_orphan_copies", lambda *args: 0)
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with server, httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            start = time.perf_counter()
            try:
                async for update in ki.ingest_site("docs", SEED, scope="domain", max_pages=size):
                    if update.phase == "fetch" and update.fetched % 100 == 0:
                        print("progress", source, size, delay, update.fetched, round(time.perf_counter()-start, 1), flush=True)
                outcome = update.phase
            except AcquisitionError as exc:
                outcome = str(exc)
            elapsed = time.perf_counter() - start
            rss.append(process.memory_info().rss)
            print("BENCH", json.dumps(dict(source=source, size=size, delay=delay, elapsed=elapsed, visits=visits,
                cap=size*4, stored=await asyncio.to_thread(store.count_chunks, "docs"), peak_bytes=peak_bytes, writes=len(samples),
                mean_ms=statistics.mean(samples), p95_ms=sorted(samples)[int(len(samples)*.95)],
                max_ms=max(samples), start_rss=rss[0], peak_rss=max(rss), outcome=outcome)), flush=True)
            assert visits <= size * 4
            assert outcome == "done" and await asyncio.to_thread(store.count_chunks, "docs") == size
    finally:
        await asyncio.to_thread(store.close)
        await asyncio.to_thread(journal.close)
