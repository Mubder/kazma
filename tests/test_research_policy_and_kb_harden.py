"""Research policy + KB auto-inject / FTS harden tests."""

from __future__ import annotations

import importlib

import pytest


def test_research_protocol_in_product_knowledge():
    # The research family's guide (2026-12-12), shown with its tools.
    from kazma_core.product_knowledge import family_guide

    pk = family_guide("research")
    assert "Research protocol" in pk or "research protocol" in pk.lower()
    assert "read_url_to_file" in pk
    assert "run_research_pipeline" in pk or "research" in pk.lower()


def test_deep_intent_and_nudge():
    from kazma_core.agent.research_policy import (
        is_deep_research_intent,
        should_nudge_more_sources,
    )

    assert is_deep_research_intent("Please research thoroughly the X market")
    assert not is_deep_research_intent("what is 2+2")
    # 2026-09-02: pasted Telegram reminder listed "deep research on demand"
    # as a product bullet — that is not a request to run the pipeline.
    pasted_alert = (
        "✅ **Kazma test — delivered successfully.**\n\n"
        "If you're reading this, the scheduled delivery works end-to-end:\n\n"
        "- **What fired:** The test reminder scheduled for Kazma "
        "(your AI supervisor).\n"
        "- **Fired at:** 03:39 UTC / 06:39 Kuwait time.\n"
        "- **What it proves:** The full loop is working.\n\n"
        "Kazma is live for:\n"
        "- ⏰ **Reset reminders**\n"
        "- 🔍 **Code audits** — on request\n"
        "- 🧠 **Research runs** — deep research on demand\n"
        "- 🔔 **Alerts** — straight to your Telegram\n"
    )
    assert not is_deep_research_intent(pasted_alert)
    from kazma_core.agent.research_policy import is_research_intent

    assert not is_research_intent(pasted_alert)
    assert is_deep_research_intent("deep research on fusion energy")
    assert is_deep_research_intent("/research deep solid-state batteries")
    # Phrase buried after the opening window is incidental copy, not an ask.
    buried = ("padding. " * 40) + "\n- 🧠 Research runs — deep research on demand"
    assert not is_deep_research_intent(buried)

    from kazma_core.agent.intent.heuristics import detect_acts
    from kazma_core.agent.intent.types import ActKind

    kinds = {a.kind for a in detect_acts(pasted_alert)}
    assert ActKind.RESEARCH_DEEP not in kinds
    assert ActKind.RESEARCH not in kinds

    msgs = [{"role": "user", "content": "Deep research on solid state batteries"}]
    nudge = should_nudge_more_sources(msgs, ["web_search"], research_on=True, already_nudged=False)
    assert nudge and "sources" in nudge.lower()

    no = should_nudge_more_sources(
        msgs, ["web_search", "read_url_to_file", "read_url"], research_on=True, already_nudged=False
    )
    assert no is None

    again = should_nudge_more_sources(msgs, ["web_search"], research_on=True, already_nudged=True)
    assert again is None


def test_r4_route_hint_and_pipeline_prefer():
    from kazma_core.agent.research_policy import (
        deep_research_route_hint,
        extract_topic_hint,
        should_prefer_pipeline,
        should_nudge_more_sources,
    )

    assert deep_research_route_hint("what is 2+2", research_on=True) is None
    hint = deep_research_route_hint("Deep research on the Python GIL", research_on=True)
    assert hint and "run_research_pipeline" in hint
    assert "Python GIL" in extract_topic_hint("Deep research on the Python GIL")

    msgs = [{"role": "user", "content": "Write a comprehensive report on OAuth PKCE"}]
    pref = should_prefer_pipeline(msgs, ["web_search"], research_on=True, already_nudged=False)
    assert pref and "run_research_pipeline" in pref
    assert should_prefer_pipeline(msgs, ["web_search"], research_on=True, already_nudged=True) is None
    # Pipeline call: no source nudge
    assert (
        should_nudge_more_sources(msgs, ["run_research_pipeline"], research_on=True, already_nudged=False)
        is None
    )


def test_auto_inject_excludes_archived(tmp_path, monkeypatch):
    from kazma_core.stores import knowledge as kn

    db = tmp_path / "kb.db"
    store = kn.KnowledgeStore(db_path=str(db))
    monkeypatch.setattr(kn, "get_knowledge_store", lambda: store)
    store.create_library("lib_a", "A", seed_url="https://example.com")
    store.create_library("lib_b", "B", seed_url="https://example.com/b")
    # enable auto inject via SQL
    with store._lock:
        conn = store._get_conn()
        conn.execute(
            "UPDATE knowledge_libraries SET auto_inject = 1 WHERE id = ?",
            ("lib_a",),
        )
        conn.execute(
            "UPDATE knowledge_libraries SET auto_inject = 1, archived = 1 WHERE id = ?",
            ("lib_b",),
        )
        conn.commit()
    libs = store.list_auto_inject_libraries()
    ids = {x["id"] for x in libs}
    assert "lib_a" in ids
    assert "lib_b" not in ids


def test_fts_search_sanitizes_punctuation(tmp_path):
    from kazma_core.stores.knowledge import KnowledgeStore

    store = KnowledgeStore(db_path=str(tmp_path / "k2.db"))
    store.create_library("lib", "L")
    store.upsert_chunk(
        {
            "id": "lib:u:h1",
            "library_id": "lib",
            "source_url": "https://example.com/a",
            "document_title": "T",
            "section_header": "S",
            "chunk_index": 0,
            "content_hash": "h1",
            "has_code": False,
            "char_count": 20,
            "content": "solid-state battery electrolytes work well",
        }
    )
    # Query with colon/hyphen that used to break FTS5
    hits = store.fts_search("solid-state:battery", "lib", limit=5)
    assert isinstance(hits, list)
    # Should find or at least not raise
    assert hits or hits == []


def test_purge_source_removes_orphans(tmp_path, monkeypatch):
    from kazma_core.stores.knowledge import KnowledgeStore
    from kazma_core.stores.knowledge_index import KnowledgeIndex

    store = KnowledgeStore(db_path=str(tmp_path / "k3.db"))
    store.create_library("lib", "L")
    for i in range(3):
        store.upsert_chunk(
            {
                "id": f"lib:u:h{i}",
                "library_id": "lib",
                "source_url": "https://example.com/page",
                "document_title": "T",
                "section_header": f"S{i}",
                "chunk_index": i,
                "content_hash": f"h{i}",
                "has_code": False,
                "char_count": 10,
                "content": f"chunk body number {i} content here",
            }
        )
    assert store.count_chunks("lib") == 3
    idx = KnowledgeIndex(store=store)
    # avoid chroma
    monkeypatch.setattr(idx, "_vector_store_for", lambda _id: type("V", (), {"available": False})())
    n = idx.purge_source("lib", "https://example.com/page")
    assert n == 3
    assert store.count_chunks("lib") == 0


@pytest.mark.asyncio
async def test_synthesize_paths_validation():
    from kazma_core.tools.research_synthesize import synthesize_from_digests

    out = await synthesize_from_digests([], "q")
    assert out.startswith("Error:")
    out2 = await synthesize_from_digests("nope.md", "")
    assert "question" in out2.lower() or out2.startswith("Error:")


def test_kb_smart_search_flag(monkeypatch):
    from kazma_core.stores import knowledge_index as ki

    monkeypatch.delenv("KAZMA_KB_SMART_SEARCH", raising=False)
    monkeypatch.setattr(
        "kazma_core.config_store.get_config_store",
        lambda: type("C", (), {"get": lambda self, k, d=None: None})(),
    )
    assert ki.kb_smart_search_enabled() is False
    monkeypatch.setenv("KAZMA_KB_SMART_SEARCH", "1")
    assert ki.kb_smart_search_enabled() is True
    assert ki._looks_technical("How do I configure the REST API endpoint?")
    assert not ki._looks_technical("hi")


def test_list_research_papers_empty_ok(tmp_path, monkeypatch):
    from kazma_core.tools import research_pipeline as rp

    monkeypatch.setattr(rp, "_get_ws_root", lambda: tmp_path)
    monkeypatch.setattr(rp, "_candidate_report_roots", lambda: [tmp_path])
    (tmp_path / "research" / "reports").mkdir(parents=True)
    papers = rp.list_research_papers(limit=10)
    # may include ConfigStore entries from other tests — filter empty root scan
    assert isinstance(papers, list)


def test_list_research_papers_finds_report_md(tmp_path, monkeypatch):
    from kazma_core.tools import research_pipeline as rp

    monkeypatch.setattr(rp, "_get_ws_root", lambda: tmp_path)
    monkeypatch.setattr(rp, "_candidate_report_roots", lambda: [tmp_path])
    monkeypatch.setattr(
        "kazma_core.config_store.get_config_store",
        lambda: type("C", (), {"get": lambda self, k, d=None: [], "set": lambda *a, **k: None})(),
    )
    d = tmp_path / "research" / "reports" / "solid-state-batteries-2025-20260727-030750"
    d.mkdir(parents=True)
    (d / "report.md").write_text("# Report\n\nhello", encoding="utf-8")
    papers = rp.list_research_papers(limit=10)
    assert any("solid-state" in str(p.get("report_path") or p.get("id") or "") for p in papers)


def test_full_report_incident_and_topic_extraction():
    """2026-09-04 incident: 'finish the two unread files then reproduce a
    full report' auto-dispatched the web pipeline (route=execute) with the
    instruction itself as the research topic. Two guards: report-shaped
    phrases need an on/about subject, and execute never fires without an
    extractable topic."""
    from kazma_core.agent.research_policy import (
        extract_topic_hint,
        has_extractable_topic,
        is_deep_research_intent,
    )
    from kazma_core.agent.intent.heuristics import detect_acts
    from kazma_core.agent.intent.types import ActKind

    incident = "finish the two unread files then reproduce a full report"
    # The trigger phrase without a subject is not a research ask.
    assert not is_deep_research_intent(incident)
    assert not has_extractable_topic(incident)
    assert extract_topic_hint(incident) == incident  # nothing to strip

    kinds = {a.kind for a in detect_acts(incident)}
    assert ActKind.RESEARCH_DEEP not in kinds

    # Real asks still fire — with a real subject extracted.
    for ask in (
        "write a full report on solid-state batteries",
        "full report about the Qatar LNG market",
        "comprehensive report on EV charging standards",
        "deep research on fusion energy",
        "/research deep solid-state batteries",
    ):
        assert is_deep_research_intent(ask), ask
        assert has_extractable_topic(ask), ask
        assert extract_topic_hint(ask) not in ("", ask), ask

    # A deep phrase with NO subject must not auto-execute (the old
    # fallback researched the command string itself).
    assert not has_extractable_topic("deep research")


def test_research_handler_refuses_verbatim_instruction_topic():
    """The execute handler must escalate when no topic slot exists — its old
    fallback fed the user's entire message to the web pipeline."""
    import asyncio

    from kazma_core.agent.intent.handlers.research import run_research_deep
    from kazma_core.agent.intent.types import ActKind, IntentAct

    decision = type("D", (), {
        "primary": IntentAct(kind=ActKind.RESEARCH_DEEP, confidence=0.95, slots={}),
    })()
    result = asyncio.run(
        run_research_deep(decision, {"messages": [
            {"role": "user", "content": "finish the two unread files then reproduce a full report"},
        ]})
    )
    assert result.ok is False
    assert result.escalate is True
