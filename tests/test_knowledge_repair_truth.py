"""The Knowledge repair pass reports what it found, and reaches every library.

An embedder that answers with nothing (a local model that will not load, a
remote endpoint refusing every batch) made the pass add zero vectors, count
nothing as wrong and label the library "rebuilding" for good: no bad pass,
no alert, readiness "ok". And a pass whose budget a slow scan of the same old
libraries used up never reached a newer library missing every vector, then
said every chunk had its vector. Now a batch the embedder makes nothing for
fails its library for the pass (three such passes alert), measuring keeps
part of the budget for embedding and starts where the last pass stopped,
and readiness says only what was measured.
"""

from __future__ import annotations

import logging
import types

import pytest
from kazma_core.memory import vector_store_global as vsg
from kazma_core.stores import knowledge_index as ki

from tests.test_knowledge_meaning_search import _Embedder, _seed
from tests.test_knowledge_vectors import TEXTS, fresh_sweep, kb  # noqa: F401  (fixtures)


class _Silent(_Embedder):
    """An embedder that answers every call with empty vectors."""

    def encode(self, text):
        return []

    def encode_batch(self, texts):
        return [[] for _ in texts]


# ── an embedder that makes nothing ────────────────────────────────────────


def test_an_embedder_that_makes_nothing_fails_the_pass_and_alerts_after_three(kb, monkeypatch, caplog):  # noqa: F811
    from kazma_core.observability import ops_alerts

    _seed(kb, "api", TEXTS)
    raised: list[tuple] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, body, **k: raised.append((key, body)))
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: _Silent())
    index = ki.KnowledgeIndex(kb.store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: index)
    with caplog.at_level(logging.WARNING, logger=ki.__name__):
        for n in range(3):
            with pytest.raises(RuntimeError, match="api"):
                ki.run_repair_sweep(time_budget_s=30)
            report = ki._last_repair_report()
            assert report["failed"]["api"].startswith("the embedder made no vector")
            assert report["not_embedded"] == 3 and report["embedded"] == 0
            assert [key for key, _b in raised] == ([] if n < 2 else ["knowledge.meaning_search"])
    assert "the embedder made no vectors" in raised[0][1]
    assert index.health("api")["state"] == "failed"
    assert ki.vector_readiness()["status"] == "degraded"
    assert any("made no vector" in r.getMessage() for r in caplog.records)

    # The control: an embedder that answers again ends the failure at once.
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: _Embedder())
    healthy = ki.KnowledgeIndex(kb.store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: healthy)
    report = ki.run_repair_sweep(time_budget_s=30)
    assert report["failed"] == {} and report["embedded"] == 3
    assert ki._last_repair_report()["bad_passes"] == 0 and healthy.health("api")["state"] == "ok"


def test_some_vectors_made_is_a_backlog_not_a_failure(kb, monkeypatch):  # noqa: F811
    """The other side: an embedder that makes some of a batch's vectors is
    not failing; what it skipped waits for the next pass."""

    class Partial(_Embedder):
        def encode_batch(self, texts):
            return [[] if "Tokens" in t else self.encode(t) for t in texts]

    _seed(kb, "api", TEXTS)
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: Partial())
    report = ki.KnowledgeIndex(kb.store).backfill_vectors(time_budget_s=30)
    assert report["failed"] == {} and report["embedded"] == 2 and report["missing"] == 1


# ── a slow scan never starves a library, nor claims full coverage ────────


def _slow_scan(monkeypatch, seconds: float) -> list[float]:
    """This module's clock: each library measured takes *seconds*."""
    now = [0.0]
    real = vsg.VectorStore.models

    def models(self):
        now[0] += seconds
        return real(self)

    monkeypatch.setattr(vsg.VectorStore, "models", models)
    monkeypatch.setattr(ki, "time", types.SimpleNamespace(monotonic=lambda: now[0], time=lambda: 1.0))
    return now


def test_a_slow_scan_leaves_budget_to_embed_and_the_next_pass_starts_where_it_stopped(kb, monkeypatch):  # noqa: F811
    for library in ("old1", "old2", "old3"):
        _seed(kb, library, TEXTS)
    kb.index.backfill_vectors(time_budget_s=30)  # the older ones are whole
    _seed(kb, "newer", ["Webhooks need a signing secret", "Retries back off exponentially"])
    _slow_scan(monkeypatch, 10.0)  # every library's scan takes a third of the budget
    first = kb.index.backfill_vectors(time_budget_s=30)
    assert first["complete"] is False and first["unmeasured"] == 2
    assert "newer" in first["coverage"], "the never-measured library is measured first"
    assert first["embedded"] == 2, "the budget kept for embedding reached it"
    second = kb.index.backfill_vectors(time_budget_s=30)
    measured = set(first["coverage"]) | set(second["coverage"])
    assert measured == {"old1", "old2", "old3", "newer"}, "the next pass measured the ones left"


def test_readiness_never_claims_coverage_for_libraries_it_did_not_measure(monkeypatch):
    monkeypatch.setattr(ki, "_SWEEP", {"report": {"unavailable": False, "failed": {}, "missing": 0,
                                                  "unmeasured": 2, "coverage": {"api": [6, 6]},
                                                  "fts": {"ok": True}},
                                       "unavailable": False, "bad_passes": 0, "at": 1_700_000_000.0})
    line = ki.vector_readiness()
    assert line["status"] == "ok" and line["unmeasured_libraries"] == 2
    assert "every chunk" not in line["detail"] and "2 library(ies) not measured" in line["detail"]
    assert "kazma_kb_vector_libraries_unmeasured 2" in ki.repair_metric_lines()
    # The control: a pass that measured every library may say so.
    monkeypatch.setitem(ki._SWEEP["report"], "unmeasured", 0)
    assert ki.vector_readiness()["detail"] == "every chunk has a vector of the active embedder"


def test_a_library_whose_scan_outlasts_the_budget_is_still_embedded(kb, monkeypatch):  # noqa: F811
    """A scan longer than the whole pass found the same missing chunks every
    pass and embedded none; what a pass found is carried to the next, which
    embeds it before it measures again."""
    _seed(kb, "slow", ["Webhooks need a signing secret", "Retries back off exponentially"])
    _slow_scan(monkeypatch, 11.0)  # one library's scan alone outlasts a 10-second pass
    passes = [kb.index.backfill_vectors(time_budget_s=10) for _ in range(3)]
    assert passes[0]["missing"] == 2 and passes[0]["embedded"] == 0 and passes[0]["complete"] is False
    assert sum(p["embedded"] for p in passes) == 2, [(p["missing"], p["embedded"]) for p in passes]
    assert passes[-1]["missing"] == 0
    assert kb.index._carried == []


def test_carried_work_of_a_library_made_again_is_not_written_into_it(kb, monkeypatch):  # noqa: F811
    """The other side: carried chunks belong to the library they were found
    in; one deleted and made again since is never written into by them."""
    _seed(kb, "slow", ["Webhooks need a signing secret", "Retries back off exponentially"])
    _slow_scan(monkeypatch, 11.0)
    assert kb.index.backfill_vectors(time_budget_s=10)["missing"] == 2
    kb.index.delete_library("slow")
    kb.store.create_library("slow", "Slow again")
    later = kb.index.backfill_vectors(time_budget_s=10)
    assert later["embedded"] == 0 and kb.index._carried == []
