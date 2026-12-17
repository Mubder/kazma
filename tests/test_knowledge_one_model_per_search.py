"""One search, one publication: one embedding model, start to end.

A library's vector store read the embedder's identity, then encoded the
question -- and a model saved between the two (Settings lets the shared
embedder go) made the question vector with the new model while the filter
named the old one: a collection holding only the old model's vectors was
searched unfiltered with the new model's question. A publication tagged
its batch with the identity it read first and embedded it with whichever
model the store took next: the new model's vectors carried the old tag, and
the repair never made them again.

Now a search and a publication pin one embedder (``VectorStore.pin``): the
question is encoded, filtered and compared with that model alone, a search
that saw a model saved while it ran reads again with that model's filter,
and every vector is tagged by the model that made it.
"""

from __future__ import annotations

import pytest
from kazma_core.memory import embedder as embedder_module
from kazma_core.memory import vector_store_global as vsg
from kazma_core.stores import knowledge_ingest

from tests.test_knowledge_meaning_search import _matches
from tests.test_knowledge_search_outcome import _Other, _seed, _Words, vectors  # noqa: F401

QUESTION = "webhook signatures"
OLD, NEW = _Words(), _Other()


def _made_by(vector: list[float], text: str) -> str:
    """Which of the two models made *vector* of *text* ("" when neither)."""
    for model in (OLD, NEW):
        if vector == pytest.approx(vsg._unit(model.encode(text[:vsg._EMBED_MAX_CHARS]))):
            return vsg.embedder_identity(model)
    return ""


@pytest.fixture()
def switch_after_first_identity(monkeypatch):
    """A model is saved right after the first embedder identity is read
    while it is armed: between a store naming its model and using it."""
    armed = {"on": False}
    real = vsg.embedder_identity

    def identity(model):
        found = real(model)
        if armed["on"] and model is OLD:
            armed["on"] = False
            monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: NEW)
            embedder_module.reset_embedder()
        return found

    monkeypatch.setattr(vsg, "embedder_identity", identity)
    return armed


def _spy_comparisons(index, libraries, monkeypatch) -> list[tuple[list[float], set[str]]]:
    """Every question vector compared, with the models of the stored vectors
    it could be compared with (the query's filter, or the ids it looked up)."""
    seen: list[tuple[list[float], set[str]]] = []
    for library in libraries:
        collection = index._vector_store_for(library)._collection

        def query(query_embeddings, n_results, where=None, _c=collection, _real=collection.query):
            models = {meta.get("model") for _v, _d, meta in _c.rows.values() if _matches(meta, where)}
            seen.append((list(query_embeddings[0]), models))
            return _real(query_embeddings, n_results, where=where)

        monkeypatch.setattr(collection, "query", query)
    real_similarities = vsg.VectorStore.similarities

    def similarities(self, embedding, ids, *, model):
        seen.append((list(embedding), {model}))
        return real_similarities(self, embedding, ids, model=model)

    monkeypatch.setattr(vsg.VectorStore, "similarities", similarities)
    return seen


def test_a_model_saved_during_a_search_never_mixes_two_models(vectors, monkeypatch, switch_after_first_identity):
    store, index = vectors
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: OLD)
    embedder_module.reset_embedder()
    for library in ("older", "newer"):
        _seed(store, library)
    index.backfill_vectors(time_budget_s=30)
    seen = _spy_comparisons(index, ("older", "newer"), monkeypatch)

    switch_after_first_identity["on"] = True
    index.search_all_sync(QUESTION, ["older", "newer"])
    assert not switch_after_first_identity["on"], "the model was saved during the search"
    assert seen
    for vector, models in seen:
        made = _made_by(vector, QUESTION)
        assert made, "a question vector neither model made"
        assert models <= {made}, f"a question of {made} compared with vectors of {models - {made}}"


def test_a_search_with_no_model_saved_compares_one_model(vectors, monkeypatch):
    """The control: no switch, the same spies, every comparison is the
    active model's against its own vectors."""
    store, index = vectors
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: OLD)
    embedder_module.reset_embedder()
    for library in ("older", "newer"):
        _seed(store, library)
    index.backfill_vectors(time_budget_s=30)
    seen = _spy_comparisons(index, ("older", "newer"), monkeypatch)
    assert index.search_all_sync(QUESTION, ["older", "newer"])
    assert {_made_by(vector, QUESTION) for vector, _m in seen} == {vsg.embedder_identity(OLD)}


def test_a_model_saved_during_a_publication_tags_each_vector_with_its_maker(vectors, monkeypatch,
                                                                              switch_after_first_identity):
    store, index = vectors
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: OLD)
    embedder_module.reset_embedder()
    store.create_library("docs", "Docs")
    switch_after_first_identity["on"] = True
    page = "# Webhooks\n\nWebhook signatures are checked with the shared secret.\n\n## Tokens\n\nA token lasts an hour.\n"
    knowledge_ingest._store_page(index, "docs", "https://docs.example.test/webhooks", page)
    assert not switch_after_first_identity["on"], "the model was saved during the publication"

    rows = index._vector_store_for("docs")._collection.rows
    chunks = store.get_chunks_by_ids(list(rows))
    assert rows and len(chunks) == len(rows)
    for chunk_id, (vector, _doc, meta) in rows.items():
        assert _made_by(vector, chunks[chunk_id]["content"]) == meta["model"], \
            "a vector tagged with a model that did not make it"

    # The repair pass makes the old model's vectors again with the new one.
    index.backfill_vectors(time_budget_s=30)
    wanted = vsg.embedder_identity(NEW)
    for chunk_id, (vector, _doc, meta) in index._vector_store_for("docs")._collection.rows.items():
        assert meta["model"] == wanted and _made_by(vector, chunks[chunk_id]["content"]) == wanted
