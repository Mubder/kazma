"""The knowledge-base API: behaviour, and no SQLite on the event loop.

The 2026-09-22 audit found no route test for ``kazma_ui/kb_api.py`` at all,
and every handler was ``async def`` calling the synchronous SQLite knowledge
store — and the ConfigStore-backed job registry, once per crawl progress
update — directly on the loop that serves every SSE and WebSocket stream
(AGENTS.md §26E).

The fakes below RECORD every call made on the event loop instead of raising:
the handlers catch ``Exception`` and would turn a raise into a quiet
``ok: false``. The walk drives every route in the router's own table, so a new
route is covered the day it is added — and fails here, asking for a request
body, if the walk does not know how to call it.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _on_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class _Recorder:
    def __init__(self) -> None:
        self.on_loop: list[str] = []

    def __call__(self, name: str) -> None:
        if _on_loop():
            self.on_loop.append(name)


class _Store:
    def __init__(self, seen: _Recorder) -> None:
        self.seen = seen
        self.libs: dict[str, dict[str, Any]] = {}
        self.archived: set[str] = set()

    def list_libraries(self):
        self.seen("store.list_libraries")
        return [v for k, v in self.libs.items() if k not in self.archived]

    def list_archived_libraries(self):
        self.seen("store.list_archived_libraries")
        return [v for k, v in self.libs.items() if k in self.archived]

    def get_library(self, lib_id):
        self.seen("store.get_library")
        return self.libs.get(lib_id)

    # Which library of this id exists now (its created_at), as the real store
    # answers before a delete records what it owes.
    def library_generation(self, lib_id):
        self.seen("store.library_generation")
        lib = self.libs.get(lib_id)
        return None if lib is None else str(lib.get("created_at") or "made")

    # What a delete owes and has finished, as the real store records it.
    def owe_removal(self, lib_id, copy, generation, *, crawl_jobs=None):
        self.seen("store.owe_removal")
        if crawl_jobs is not None:
            self.crawl_snapshot = dict(crawl_jobs)
        self.__dict__.setdefault("owed", {})[(lib_id, copy)] = generation

    def hold_crawl_generation(self, lib_id):
        from contextlib import nullcontext

        self.seen("store.hold_crawl_generation")
        return nullcontext(None if lib_id in self.archived else self.library_generation(lib_id))

    def removal_done(self, lib_id, copy, generation):
        self.seen("store.removal_done")
        if self.__dict__.setdefault("owed", {}).get((lib_id, copy)) == generation:
            self.owed.pop((lib_id, copy))

    # The copies lock and which library holds the id while it is held.
    def copies(self, lib_id):
        from contextlib import nullcontext

        from kazma_core.stores.knowledge import CopiesHeld

        self.seen("store.copies")
        return nullcontext(CopiesHeld(self, lib_id, self.library_generation(lib_id)))

    def removals_owed(self, lib_id=None):
        self.seen("store.removals_owed")
        return [{"library_id": k[0], "copy": k[1]} for k in self.__dict__.get("owed", {})
                if lib_id is None or k[0] == lib_id]

    # How the store names a library in the caller's space (Spaces S1-13), as
    # an install that does not enforce Spaces answers: the slug, and the id.
    def library_id_for(self, raw):
        from kazma_core.stores.knowledge import _slugify_library_id

        self.seen("store.library_id_for")
        return _slugify_library_id(raw)

    def own_library_id(self, raw):
        self.seen("store.own_library_id")
        return raw

    def _tenant_filter_enabled(self):
        return False

    def create_library(self, lib_id, *, name="", description="", seed_url=""):
        self.seen("store.create_library")
        self.libs[lib_id] = {"id": lib_id, "name": name, "description": description, "seed_url": seed_url}
        return self.libs[lib_id]

    def update_library(self, lib_id, **fields):
        self.seen("store.update_library")
        if lib_id not in self.libs:
            return None
        self.libs[lib_id].update({k: v for k, v in fields.items() if v is not None})
        return self.libs[lib_id]

    def archive_library(self, lib_id, archived=True):
        self.seen("store.archive_library")
        if lib_id not in self.libs:
            return False
        (self.archived.add if archived else self.archived.discard)(lib_id)
        return True

    def list_chunks(self, lib_id, *, limit=100, offset=0):
        self.seen("store.list_chunks")
        chunks = [
            {
                "id": f"{lib_id}-c{i}", "source_url": "https://example.com/", "document_title": "T",
                "section_header": "", "chunk_index": i, "char_count": 1, "has_code": False, "content": "x",
            }
            for i in range(2)
        ]
        return chunks[offset : offset + limit]

    def count_chunks(self, lib_id):
        self.seen("store.count_chunks")
        return 2

    def library_exists(self, lib_id):
        self.seen("store.library_exists")
        return lib_id in self.libs

    def closed_to_documents(self, lib_id, generation):
        from contextlib import nullcontext

        self.seen("store.closed_to_documents")
        return nullcontext()

    def library_document_ids(self, lib_id, *, generation=None, taken_out=False):
        self.seen("store.library_document_ids")
        return []

    def ensure_capacity(self, library_id=None):
        self.seen("store.ensure_capacity")

    def crawl_scope(self, lib_id):
        self.seen("store.crawl_scope")
        return (self.libs.get(lib_id) or {}).get("crawl_scope", "")

    def crawl_page_limit(self, lib_id):
        self.seen("store.crawl_page_limit")
        return self.libs[lib_id].get("crawl_page_limit")

    def set_crawl_page_limit(self, lib_id, limit):
        self.seen("store.set_crawl_page_limit")
        self.libs[lib_id]["crawl_page_limit"] = limit

    def set_crawl_scope(self, lib_id, scope):
        self.seen("store.set_crawl_scope")
        self.libs[lib_id]["crawl_scope"] = scope

    def set_chunk_count(self, lib_id, count):
        self.seen("store.set_chunk_count")


class _Index:
    def __init__(self, store: _Store) -> None:
        self.store = store

    def health(self, lib_id):
        self.store.seen("index.health")
        return {"library_id": lib_id, "vector_available": True, "state": "rebuilding",
                "sqlite_chunks": 2, "vector_chunks": 1}

    def delete_library(self, lib_id, *, generation=None):
        self.store.seen("index.delete_library")
        return self.store.libs.pop(lib_id, None) is not None

    async def search(self, query, lib_id, *, top_k):
        from kazma_core.stores.knowledge_index import KnowledgeHit

        return [
            KnowledgeHit(
                chunk_id="c1", content=f"hit for {query}", score=1.0, library_id=lib_id,
                source_url="https://example.com/", document_title="T", section_header="",
                chunk_index=0, has_code=False,
            )
        ][:top_k]


@pytest.fixture
def kb(monkeypatch: pytest.MonkeyPatch, tmp_path):
    # Re-pointed for the Knowledge audit (2026-10-13): crawl state has one
    # source, the crawl journal (KB-E14: the kb.ingest_jobs registry and the
    # API's in-memory copy are gone), so the walk runs on a private settings
    # store and reads progress from the journal.
    from kazma_core import config_store
    import kazma_core.stores.knowledge as knowledge
    import kazma_core.stores.knowledge_index as knowledge_index
    import kazma_core.stores.knowledge_ingest as knowledge_ingest
    import kazma_ui.kb_api as kb_api

    journal = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: journal)
    seen = _Recorder()
    store = _Store(seen)
    index = _Index(store)

    async def ingest_url(lib_id, url, *, document_title="", name=""):
        store.libs.setdefault(lib_id, {"id": lib_id, "name": name or lib_id, "seed_url": url})
        return SimpleNamespace(pages_fetched=1, pages_failed=0, chunks_new=1, chunks_skipped=0,
                               pages_unchanged=0, library_created=True, errors=[])

    async def ingest_site(lib_id, url, max_pages=None, **kwargs):
        for phase in ("crawling", "done"):
            yield knowledge_ingest.ProgressUpdate(
                phase=phase, discovered=1, fetched=1, ingested=1, skipped=0, failed=0,
                pages_unchanged=0, current_url=url, message="", errors=[],
            )

    monkeypatch.setattr(knowledge, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(knowledge_ingest, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: index)
    monkeypatch.setattr(knowledge_ingest, "ingest_url", ingest_url)
    monkeypatch.setattr(knowledge_ingest, "_ingest_site_impl", ingest_site)

    app = FastAPI()
    router = kb_api.create_kb_router()
    app.include_router(router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, store=store, seen=seen, router=router)
    journal.close()


def _wait_for_job(client: TestClient, job_id: str) -> dict[str, Any]:
    """The crawl job once it has finished, polled to a deadline.

    30 s, not 5: the crawl runs in a thread of its own, and on a loaded CI
    runner (a 42-minute run on 2026-11-11) five seconds went by with no job
    to show. The failure names the last answer -- its status and body --
    which the old message (``never finished: {}``) threw away, so a 404, a
    busy journal and a slow thread could not be told apart.
    """
    deadline = time.monotonic() + 30
    last: tuple[int, Any] = (0, None)
    while time.monotonic() < deadline:
        resp = client.get(f"/api/kb/jobs/{job_id}")
        body = resp.json()
        job = (body.get("job") if isinstance(body, dict) else None) or {}
        if job.get("finished_at"):
            return job
        last = (resp.status_code, body)
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never finished; last answer: HTTP {last[0]} {last[1]}")


def test_library_lifecycle(kb):
    c = kb.client
    assert c.post("/api/kb/libraries", json={"id": "Docs Lib", "name": "Docs"}).json()["ok"]
    (lib_id,) = kb.store.libs
    [listed] = c.get("/api/kb/libraries").json()["libraries"]
    assert listed["id"] == lib_id
    # How much meaning search reaches is on the page, as the repair sweep
    # last recorded it (KB-E03: "rebuilding" while fewer than all chunks
    # carry a vector of the model in use).
    assert listed["meaning_search"] == {"available": True, "state": "rebuilding", "vectors": 1, "chunks": 2}
    assert c.get(f"/api/kb/libraries/{lib_id}").json()["library"]["name"] == "Docs"
    duplicate = c.post("/api/kb/libraries", json={"id": "Docs Lib"})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "library_exists"
    assert c.patch(f"/api/kb/libraries/{lib_id}", json={"auto_inject": "true"}).json()["ok"]
    assert kb.store.libs[lib_id]["auto_inject"] is True
    assert c.post(f"/api/kb/libraries/{lib_id}/archive").json()["ok"]
    assert c.get("/api/kb/libraries").json()["libraries"] == []
    archived = c.get("/api/kb/libraries/archived/list").json()["libraries"]
    assert [lib["id"] for lib in archived] == [lib_id]
    assert c.post(f"/api/kb/libraries/{lib_id}/unarchive").json()["ok"]
    chunks = c.get(f"/api/kb/libraries/{lib_id}/chunks").json()
    assert chunks["ok"] and chunks["total"] == 2 and chunks["chunks"][0]["preview"] == "x"
    assert c.delete(f"/api/kb/libraries/{lib_id}").json()["ok"]
    gone = c.get(f"/api/kb/libraries/{lib_id}")
    assert gone.status_code == 404 and gone.json()["code"] == "not_found"
    assert kb.seen.on_loop == []


def test_unknown_library_is_not_found_everywhere(kb):
    # Re-pointed (KB-S05): a refusal answers a non-2xx status with a stable
    # code the page words in its own language.
    c = kb.client
    for response in (c.get("/api/kb/libraries/nope"), c.post("/api/kb/libraries/nope/archive"),
                     c.patch("/api/kb/libraries/nope", json={"name": "x"}),
                     c.delete("/api/kb/libraries/nope"), c.post("/api/kb/libraries/nope/refresh"),
                     c.get("/api/kb/libraries/nope/chunks"), c.get("/api/kb/jobs/nope"),
                     c.post("/api/kb/search", json={"query": "q", "library_id": "nope"})):
        assert response.status_code == 404, response.text
        assert response.json()["ok"] is False and response.json()["code"] == "not_found"


def test_search_returns_hits(kb):
    kb.store.create_library("docs", name="Docs")
    body = kb.client.post("/api/kb/search", json={"query": "rlimits", "library_id": "docs"}).json()
    assert body["ok"] and body["hits"][0]["content"] == "hit for rlimits"


def test_site_ingest_records_progress_off_the_loop(kb):
    """Progress lives in the crawl journal, written off the loop."""
    body = kb.client.post(
        "/api/kb/ingest", json={"library_id": "Site Lib", "url": "https://example.com/", "mode": "site"}
    ).json()
    assert body["ok"] and body["mode"] == "site"
    job = _wait_for_job(kb.client, body["job_id"])
    assert job["phase"] == "done" and job["library_id"] == "site_lib"
    assert job["acquisition"]["status"] == "completed"
    assert "site_lib" in kb.store.libs  # created once the crawl was admitted (KB-S09)
    assert kb.seen.on_loop == []


def test_refresh_recrawls_from_the_seed_url(kb):
    kb.store.create_library("lib1", name="L", seed_url="https://example.com/")
    body = kb.client.post("/api/kb/libraries/lib1/refresh").json()
    assert body["ok"]
    job = _wait_for_job(kb.client, body["job_id"])
    assert job["phase"] == "done" and job["kind"] == "refresh" and job["url"] == "https://example.com/"
    assert kb.seen.on_loop == []


#: Request bodies for the routes that need one. A new body-taking route fails
#: the walk with a 422 until it is listed here.
_BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", "/api/kb/libraries"): {"id": "walked"},
    ("PATCH", "/api/kb/libraries/{library_id}"): {"description": "d"},
    ("POST", "/api/kb/ingest"): {"library_id": "lib1", "url": "https://example.com/", "mode": "page"},
    ("POST", "/api/kb/search"): {"library_id": "lib1", "query": "q"},
}


def test_no_route_touches_a_store_on_the_event_loop(kb):
    kb.store.create_library("lib1", name="L", seed_url="https://example.com/")
    calls = sorted(
        ((method, route.path) for route in kb.router.routes for method in route.methods),
        key=lambda call: (call[0] == "DELETE", "refresh" in call[1]),  # deletes last: they remove lib1
    )
    assert len(calls) >= 16, calls
    started_jobs = []
    waited = False
    for method, path in calls:
        if method == "DELETE" and not waited:
            # Background crawls record progress too -- and deleting lib1
            # removes its crawls from the journal (crawl_jobs.forget_library),
            # so they are waited for before the first delete. Waited after it,
            # a crawl finishing late read back 404 (CI, 2026-11-13).
            for job_id in started_jobs:
                _wait_for_job(kb.client, job_id)
            waited = True
        url = path.replace("{library_id}", "lib1").replace("{job_id}", "lib1:none")
        resp = kb.client.request(method, url, json=_BODIES.get((method, path)))
        # Every route answers; an unknown job is a 404, never a 500.
        assert resp.status_code < 500, (method, path, resp.text)
        if resp.json().get("job_id"):
            started_jobs.append(resp.json()["job_id"])
    assert waited, "the walk no longer reaches a delete route"
    assert started_jobs, "the walk no longer starts a background crawl"
    assert kb.seen.on_loop == [], f"blocking store calls on the event loop: {sorted(set(kb.seen.on_loop))}"


def test_the_recorder_sees_the_event_loop():
    """Negative control (§28): the walk is only worth something if this fires."""
    seen = _Recorder()
    seen("off-loop")

    async def on_loop() -> None:
        seen("on-loop")
        await asyncio.to_thread(seen, "to-thread")

    asyncio.run(on_loop())
    assert seen.on_loop == ["on-loop"]
