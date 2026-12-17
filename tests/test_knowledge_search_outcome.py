"""A Knowledge search says what it could not search.

A keyword index that could not be read (missing, locked, corrupt) answered
nothing, and with meaning search unavailable the search had no layer left:
the page, the agent's tool and the chat command all said "no hits" for a
term the library holds, in English and in Arabic. The failure stayed in a
log line and a health flag that the next good query of any library
cleared. Now the store raises, the index searches with what still answers
and marks the answer partial, and when nothing answered it says the search
could not run.
"""

from __future__ import annotations

import hashlib
import math
import re

import pytest
from kazma_core.memory import vector_store_global as vsg
from kazma_core.stores.knowledge import KnowledgeKeywordSearchFailed, KnowledgeStore
from kazma_core.stores.knowledge_index import (
    KnowledgeIndex,
    KnowledgeResults,
    KnowledgeSearchUnavailable,
)

from tests._module_stubs import stub_modules
from tests.test_kb_api_contract import api  # noqa: F401  (the route's fixture)
from tests.test_knowledge_meaning_search import _chromadb_stub, _Client, _Embedder

ENGLISH = "Webhook signatures are checked with the shared secret"
ARABIC = "يتحقق الخادم من توقيع الطلب باستخدام المفتاح المشترك"


class _Words(_Embedder):
    """The toy embedder, for words of any script: Arabic text gets a vector."""

    def encode(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for word in re.findall(r"\w+", text.lower()):
            v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]


def _page(library: str, url: str, texts: list[str]) -> list[dict]:
    return [
        {"library_id": library, "source_url": url, "chunk_index": i, "content": t,
         "content_hash": hashlib.sha256(t.encode()).hexdigest(), "document_title": "Docs",
         "section_header": f"S{i}"}
        for i, t in enumerate(texts)
    ]


def _seed(store: KnowledgeStore, library: str = "api") -> None:
    store.create_library(library, library.title())
    url = f"https://docs.example.test/{library}"
    store.publish_page(library, url, _page(library, url, [ENGLISH, ARABIC]))


def _break_keyword_index(store: KnowledgeStore) -> None:
    store._get_conn().execute("ALTER TABLE knowledge_chunks_fts RENAME TO fts_gone")


@pytest.fixture()
def vectors(tmp_path, monkeypatch):
    """A store whose meaning search works (the in-memory Chroma)."""
    monkeypatch.setenv("KAZMA_VECTOR_PATH", str(tmp_path / "vector_memory"))
    monkeypatch.setattr(vsg, "_CLIENTS", {})
    monkeypatch.setattr(_Client, "made", [])
    monkeypatch.setattr(_Client, "settings_seen", [])
    embedder = _Words()
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: embedder)
    store = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    with stub_modules(_chromadb_stub()):
        yield store, KnowledgeIndex(store)
    store.close()


@pytest.fixture()
def keyword_only(tmp_path, monkeypatch):
    """A store with no embedder: the keyword index is its only layer."""
    monkeypatch.setenv("KAZMA_VECTOR_PATH", str(tmp_path / "vector_memory"))
    monkeypatch.setattr(vsg, "_CLIENTS", {})
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: None)
    store = KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    with stub_modules(_chromadb_stub()):
        yield store, KnowledgeIndex(store)
    store.close()


@pytest.mark.parametrize("query", ["webhook", "توقيع"], ids=["english", "arabic"])
def test_a_failed_keyword_index_with_no_meaning_search_is_unavailable_never_empty(keyword_only, query):
    store, index = keyword_only
    _seed(store)
    assert index.search_sync(query, "api"), "the library holds the term"
    _break_keyword_index(store)
    with pytest.raises(KnowledgeSearchUnavailable):
        index.search_sync(query, "api")
    with pytest.raises(KnowledgeSearchUnavailable):
        index.search_all_sync(query, ["api"])
    with pytest.raises(KnowledgeKeywordSearchFailed):
        store.fts_search(query, "api")


@pytest.mark.parametrize("query", ["webhook signatures", "توقيع الطلب"], ids=["english", "arabic"])
def test_a_failed_keyword_index_beside_meaning_search_is_a_partial_answer(vectors, query):
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    whole = index.search_sync(query, "api")
    assert whole and not whole.partial
    _break_keyword_index(store)
    found = index.search_sync(query, "api")
    assert isinstance(found, KnowledgeResults)
    assert found.partial and found.failed == ("keyword:api",)
    assert found and found[0].library_id == "api"  # meaning search still answered


def test_a_query_that_matches_nothing_is_an_empty_whole_answer(vectors):
    """The negative control: a healthy library with no match answers [] and
    claims nothing failed; a query the keyword index cannot parse is the
    query's own, not a failure."""
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    nothing = index.search_sync("zebra crossings in antarctica", "api")
    assert nothing == [] and not nothing.partial
    assert store.fts_search('"', "api") == []
    assert store.fts_problem is None


def test_a_failing_meaning_collection_is_named_beside_a_working_keyword_index(vectors, monkeypatch):
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    collection = index._vector_store_for("api")._collection

    def broken(**kwargs):
        raise RuntimeError("the collection's index is unreadable")

    monkeypatch.setattr(collection, "query", broken)
    found = index.search_sync("webhook signatures checked shared secret", "api")
    assert found and found.partial and found.failed == ("meaning:api",)


def test_the_page_says_the_search_could_not_run(api):  # noqa: F811
    api.store.create_library("api", "API")
    url = "https://docs.example.test/api"
    api.store.publish_page("api", url, _page("api", url, [ENGLISH, ARABIC]))
    ok = api.client.post("/api/kb/search", json={"library_id": "api", "query": "webhook"})
    assert ok.status_code == 200 and ok.json()["hits"] and ok.json()["partial"] is False
    _break_keyword_index(api.store)
    for query in ("webhook", "توقيع"):
        answer = api.client.post("/api/kb/search", json={"library_id": "api", "query": query})
        body = answer.json()
        assert answer.status_code == 503, body
        assert body["ok"] is False and body["code"] == "kb_search_unavailable" and body["transient"]


def test_the_agents_tool_says_the_search_could_not_run(api):  # noqa: F811
    import asyncio

    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    api.store.create_library("api", "API")
    url = "https://docs.example.test/api"
    api.store.publish_page("api", url, _page("api", url, [ENGLISH, ARABIC]))
    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    search = registry.get_tool("knowledge_search").func
    assert "# Knowledge search" in asyncio.run(search(query="webhook", library="api"))
    _break_keyword_index(api.store)
    said = asyncio.run(search(query="توقيع", library="api"))
    assert said.startswith("Error:") and "not an empty result" in said
    assert "No knowledge hits" not in said
