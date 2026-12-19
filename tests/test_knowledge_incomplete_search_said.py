"""A Knowledge search part of which could not run says so to every caller.

The index marks an answer ``partial`` when a layer that should have
answered failed (the keyword index could not be read, meaning search
answered). The Knowledge page, the agent's tool and the chat command said
so; the Documents search answered ``library_search_complete`` and "Found 0
knowledge chunks", the Memory page's search of both stores, the turn's
Knowledge context and an X reply's grounding dropped it -- an incomplete
search read as a sure "nothing". Now each carries it, with hits or none, in
English and Arabic searches alike.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from kazma_core.stores import knowledge_index as ki
from kazma_core.stores.knowledge_index import KnowledgeResults

from tests.test_knowledge_search_outcome import _break_keyword_index, _seed, vectors  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
NOTHING = "zebra crossings in antarctica"


@pytest.fixture()
def partial(vectors):  # noqa: F811
    """A library whose meaning search answers and whose keyword index cannot be read."""
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    assert not index.search_sync("webhook signatures", "api").partial  # whole while the index reads
    _break_keyword_index(store)
    return store, index


def _adapter(store, index, tmp_path):
    from kazma_core.documents.config import DocumentConfig
    from kazma_core.documents.knowledge import DocumentKnowledgeAdapter

    return DocumentKnowledgeAdapter(repository=None, knowledge_store=store, knowledge_index=index,
                                    config=DocumentConfig(storage_root=tmp_path))


@pytest.mark.parametrize("query", ["webhook signatures", "توقيع الطلب", NOTHING],
                         ids=["english", "arabic", "no-match"])
async def test_the_documents_search_says_it_is_incomplete(partial, tmp_path, query):
    store, index = partial
    answer = await _adapter(store, index, tmp_path).search_library(
        query=query, tenant_id=store.library_space("api"), library_id="api", actor_id="owner")
    data = answer.data.to_dict()
    assert answer.ok and answer.code == "library_search_partial", answer.code
    assert data["partial"] is True and data["failed"] == ["keyword:api"]
    assert "not a complete answer" in answer.message and answer.warnings
    if query == NOTHING:
        assert data["hits"] == []


async def test_a_whole_documents_search_says_it_is_complete(vectors, tmp_path):  # noqa: F811
    """The control: the same search with every layer answering."""
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    answer = await _adapter(store, index, tmp_path).search_library(
        query="webhook signatures", tenant_id=store.library_space("api"), library_id="api", actor_id="owner")
    assert answer.ok and answer.code == "library_search_complete" and not answer.warnings
    assert answer.data.to_dict()["partial"] is False and answer.data.hits


def test_the_documents_tool_and_chat_command_say_it():
    """Both read ``partial`` from the Documents search's data."""
    from kazma_gateway.agent_handler.commands import _kb_partial_note

    assert "could not run" in _kb_partial_note({"partial": True})
    assert _kb_partial_note({"partial": False}) == ""
    tool = (ROOT / "kazma-skills" / "kazma_skills" / "native" / "document_platform" / "tools.py").read_text(
        encoding="utf-8")
    body = tool[tool.index("async def document_search"):tool.index("async def document_cancel")]
    assert 'data.get("partial")' in body and "SEARCH_PARTIAL_NOTE" in body


def test_the_memory_pages_search_of_both_stores_says_it(partial, monkeypatch):
    from kazma_core.memory import federated_search as fs

    store, _index = partial
    found = fs._search_knowledge(NOTHING, mode="all_active", store=store)
    assert isinstance(found, KnowledgeResults) and found.partial and list(found) == []

    monkeypatch.setattr(fs, "_search_knowledge", lambda *a, **k: KnowledgeResults(failed=("keyword:api",)))
    out = fs.federated_search(NOTHING, include_memory=False)
    assert out["knowledge_partial"] is True and out["knowledge_error"] is None
    monkeypatch.setattr(fs, "_search_knowledge", lambda *a, **k: KnowledgeResults())
    assert fs.federated_search(NOTHING, include_memory=False)["knowledge_partial"] is False  # the control

    js = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "memory_console.js").read_text(encoding="utf-8")
    body = js[js.index("async function runFederatedSearch"):js.index("async function runGoldenEval")]
    assert "data.knowledge_partial" in body and "_knowledgePartialBanner()" in body
    from kazma_ui.i18n.catalog.memory import TRANSLATIONS

    words = TRANSLATIONS["memory.console.knowledge_search_partial"]
    assert words["en"] and words["ar"] and words["en"] != words["ar"]


def test_the_turns_knowledge_context_says_it(partial, monkeypatch):
    store, _index = partial
    store.update_library("api", auto_inject=True)
    inject = ki.build_knowledge_inject("webhook signatures", store=store)
    assert inject.hits and "could not run" in inject.footer


def test_a_whole_turn_context_says_nothing_of_it(vectors):  # noqa: F811
    store, index = vectors
    _seed(store)
    index.backfill_vectors(time_budget_s=30)
    store.update_library("api", auto_inject=True)
    inject = ki.build_knowledge_inject("webhook signatures", store=store)
    assert inject.hits and "could not run" not in inject.footer


@pytest.mark.parametrize("query", ["webhook signatures", NOTHING], ids=["hits", "no-hits"])
def test_an_x_replys_grounding_says_it(partial, monkeypatch, query):
    from kazma_core.stores import knowledge as kb_module
    from kazma_core.x_api import model_selection, ownership
    from kazma_core.x_api.reply import _knowledge_notes_sync

    store, index = partial
    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: index)
    monkeypatch.setattr(model_selection, "x_local_only", lambda: False)
    monkeypatch.setattr(ownership, "x_tenant_id", lambda: store.library_space("api"))
    grounding = _knowledge_notes_sync(query, libraries=("api",))
    assert grounding.partial is True and grounding.to_dict()["partial"] is True
    if query == NOTHING:
        assert grounding.status == "incomplete", "an incomplete search is never no_results"
    else:
        assert grounding.status == "available" and grounding.hit_count
