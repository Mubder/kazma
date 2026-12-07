"""Shadow table, note ranking, and conversation filters.

Neutral names only (Harbor, Northwind). The table is a fixture, not a
corpus an operator has to write.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from kazma_core.x_api.reply import KnowledgeGrounding, handle_summon
from kazma_core.x_api.reply_store import reset_reply_store
from kazma_core.x_api.routing import route_subject
from kazma_core.x_api.stance import MODE_DRAFT, ReplyConfig, Subject


def _cfg(**over) -> ReplyConfig:
    base = dict(
        enabled=True, mode=MODE_DRAFT, summoners=("owner",), trigger="",
        max_replies_per_day=5, max_replies_per_target_per_day=1,
        cooldown_per_thread_s=0, min_target_followers=0, poll_interval_s=600,
        subjects=(), stance_check=True,
    )
    base.update(over)
    return ReplyConfig(**base)


def _subjects(cards: tuple[dict, ...]) -> tuple[Subject, ...]:
    return tuple(
        Subject(
            id=card["id"], match=tuple(card["match"]), side=card["side"],
            target=card["target"], libraries=tuple(card.get("libraries") or ()),
        )
        for card in cards
    )


@pytest.fixture
def _store(tmp_path):
    reset_reply_store(tmp_path / "x_replies.db")
    yield
    reset_reply_store(tmp_path / "x_replies_after.db")


def test_the_shadow_table_records_the_chips_that_matched():
    from kazma_core.x_api.shadow import _matched_chips, stance_table

    rows = stance_table()
    assert [row["id"] for row in rows] == [
        "support_under_attack", "against_under_praise", "two_targets",
        "objective_no_chip", "informative_hit", "informative_miss",
        "informative_plus_support", "opposite_sides_held",
    ]
    for row in rows:
        decision = route_subject(row["text"], _subjects(row["cards"]))
        assert decision.state == row["state"], row["id"]
        chips = _matched_chips({"routing": decision.to_dict()})
        assert tuple(chips) == tuple(row["chips"]), row["id"]
        if row["state"] == "hold":
            assert decision.selected is None
        if row["id"] == "objective_no_chip":
            assert decision.matched == ()


@pytest.mark.asyncio
async def test_informative_miss_is_recorded_and_the_drafter_stays_idle(monkeypatch, _store):
    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        raise AssertionError("an empty index must not call the drafter")

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    info = Subject(id="harbor", match=("harbor",), side="informative", target="Harbor", libraries=("notes",))
    res = await handle_summon(
        summon_id="miss", parent_id="p", parent_text="When does Harbor open?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(info,)), summon_text="@kazma",
    )
    assert res.draft == "The answer is not in the selected notes."
    from kazma_core.x_api.reply_store import get_reply_store

    row = get_reply_store().get("miss")
    assert row.decision.get("informative_miss") is True


@pytest.mark.asyncio
async def test_a_composed_miss_keeps_the_position_and_the_fixed_line(monkeypatch, _store):
    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        return "Harbor stays open."

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    support = Subject(id="harbor", match=("harbor",), side="support", target="Harbor")
    info = Subject(id="hours", match=("hours",), side="informative", target="Harbor hours", libraries=("notes",))
    res = await handle_summon(
        summon_id="both", parent_id="p", parent_text="What are Harbor hours?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(support, info)), summon_text="@kazma",
    )
    assert "Harbor stays open." in res.draft
    assert "The answer is not in the selected notes." in res.draft
    from kazma_core.x_api.reply_store import get_reply_store

    assert get_reply_store().get("both").decision.get("informative_miss") is True


def test_answering_chunks_outrank_a_keyword_cousin_in_both_languages(monkeypatch):
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.reply import _knowledge_notes_sync

    searched = []

    class _Store:
        def get_library_for_tenant(self, lib, _tenant):
            if lib in ("hours-en", "hours-ar"):
                return {"id": lib, "archived": False, "chunk_count": 9}
            return None

        def fts_search(self, _query, ident, limit=3):
            searched.append(ident)
            if ident == "outside":
                return [("leak", -99.0)]
            prefix = "en" if ident == "hours-en" else "ar"
            # A mis-tagged row can outscore the answer. It must not take a slot.
            pairs = [("leak", -99.0)]
            pairs.extend((f"{prefix}-{score}", float(-score)) for score in range(9, 0, -1))
            return pairs

        def get_chunks_by_ids(self, ids):
            rows = {
                "leak": {"library_id": "outside", "content": "outside library leak", "chunk_id": "leak", "metadata": {}},
            }
            for score in range(9, 0, -1):
                for prefix, sentence in (
                    ("en", f"Harbor opens at {score}."),
                    ("ar", f"يفتح المرفأ عند {score}."),
                ):
                    ident = f"{prefix}-{score}"
                    rows[ident] = {
                        "library_id": "hours-en" if prefix == "en" else "hours-ar",
                        "content": sentence, "chunk_id": ident, "document_title": "Hours",
                        "metadata": {},
                    }
            return {ident: rows[ident] for ident in ids if ident in rows}

    monkeypatch.setattr("kazma_core.x_api.model_selection.x_local_only", lambda: True)
    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: _Store())
    with tenant_scope("default"):
        english = _knowledge_notes_sync("When does Harbor open?", libraries=("hours-en",))
        arabic = _knowledge_notes_sync("متى يفتح المرفأ؟", libraries=("hours-ar",))
    assert "outside" not in searched
    assert "Harbor opens at 9." in english.notes
    assert english.notes.index("Harbor opens at 9.") < english.notes.index("Harbor opens at 2.")
    assert "Harbor opens at 1." not in english.notes
    assert "outside library leak" not in english.notes
    assert english.hit_count == 8
    assert "يفتح المرفأ عند 9." in arabic.notes
    assert arabic.notes.index("يفتح المرفأ عند 9.") < arabic.notes.index("يفتح المرفأ عند 2.")
    assert "يفتح المرفأ عند 1." not in arabic.notes
    assert "outside" not in arabic.library_ids


def test_conversation_filters_keep_informative_composed_and_incomplete(tmp_path):
    from kazma_core.x_api.reply_store import XReplyStore

    store = XReplyStore(tmp_path / "filters.db")
    rows = {
        "info": {"effective_policy": {"side": "informative", "mood": "dry", "behaviors": ["informative"]},
                 "subject_ids": ["harbor"], "context": {"pack_complete": True, "complete": True}},
        "both": {"effective_policy": {"side": "support", "mood": "dry", "behaviors": ["support", "informative"]},
                 "subject_ids": ["harbor", "hours"], "context": {"pack_complete": True, "complete": True}},
        "gap": {"effective_policy": {"side": "support", "mood": "dry", "behaviors": ["support"]},
                "subject_ids": ["harbor"], "context": {"pack_complete": False, "complete": True}},
        "plain": {"effective_policy": {"side": "support", "mood": "dry", "behaviors": ["support"]},
                  "subject_ids": ["harbor"], "context": {"pack_complete": True, "complete": True}},
    }
    for summon_id, decision in rows.items():
        store.claim(summon_id=summon_id, parent_id="p", target_handle="owner", summoner="owner", parent_text=summon_id)
        store.record_decision(summon_id, draft="text", subject_id="harbor", decision=decision)
    assert {row.summon_id for row in store.conversation_page(side="informative")["rows"]} == {"info", "both"}
    assert {row.summon_id for row in store.conversation_page(side="composed")["rows"]} == {"both"}
    assert {row.summon_id for row in store.conversation_page(side="incomplete")["rows"]} == {"gap"}
    assert {row.summon_id for row in store.conversation_page(side="support")["rows"]} == {"both", "gap", "plain"}
    with pytest.raises(ValueError, match="Unknown stance"):
        store.conversation_page(side="voice")


def test_objective_rows_are_an_empty_subject_that_was_not_skipped(tmp_path):
    store = reset_reply_store(tmp_path / "objective.db")
    store.claim(summon_id="obj", parent_id="p", target_handle="owner", summoner="owner", parent_text="a paper")
    store.record_decision("obj", draft="a discussion", subject_id="", decision={"effective_policy": {"side": ""}})
    store.claim(summon_id="skip", parent_id="p", target_handle="owner", summoner="owner", parent_text="closed")
    store.mark_skipped("skip", "not a summon")
    from kazma_ui.x_reply_api import x_reply_conversations

    body = json.loads(x_reply_conversations().body)
    found = {row["summon_id"]: row["objective"] for row in body["rows"]}
    assert found["obj"] is True
    assert found["skip"] is False


def test_the_filter_words_exist_in_both_languages():
    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS

    page = Path(__file__).resolve().parents[1].joinpath(
        "kazma-ui", "kazma_ui", "templates", "x_studio.html",
    ).read_text(encoding="utf-8")
    for value, key in (
        ("informative", "x_studio.side_informative"),
        ("composed", "x_studio.filter_composed"),
        ("incomplete", "x_studio.filter_incomplete"),
    ):
        assert f'value="{value}"' in page
        entry = TRANSLATIONS[key]
        assert entry["en"] and entry["ar"]


def test_the_guide_names_the_four_behaviors_in_both_languages():
    guide = Path(__file__).resolve().parents[1].joinpath(
        "docs", "docs", "guide", "x-auto-reply.md",
    ).read_text(encoding="utf-8")
    assert "Harbor" in guide and "Northwind" in guide
    assert "Context incomplete" in guide
    assert "الجواب ليس في الملاحظات المحددة" in guide
    for word in ("Iran", "Kuwait", "IRGC", "Washington", "USA"):
        assert word not in guide


class _Report:
    def __init__(self, report):
        self.report = report

    def get(self, _key):
        return self.report


def _hold(monkeypatch, cfg, report):
    from kazma_core.tenant_context import tenant_scope

    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Report(report))
    monkeypatch.setattr("kazma_core.x_api.qualification.evaluate_report", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr("kazma_core.x_api.qualification.pipeline_fingerprint", lambda _cfg: "fp")
    from kazma_core.x_api.qualification import qualification_hold_code

    with tenant_scope("default"):
        return qualification_hold_code(cfg)


def test_a_new_install_does_not_publish_unattended(monkeypatch):
    assert _hold(monkeypatch, _cfg(), None) == "evaluation_missing"


def test_support_auto_does_not_wait_for_an_informative_dataset(monkeypatch):
    card = Subject(id="harbor", match=("harbor",), side="support", target="Harbor", allow_auto=True)
    assert _hold(monkeypatch, _cfg(subjects=(card,)), {"cases": []}) == ""


def test_informative_auto_needs_the_fixed_miss_line_in_the_shadow_report(monkeypatch):
    card = Subject(
        id="harbor", match=("harbor",), side="informative", target="Harbor",
        libraries=("notes",), allow_auto=True,
    )
    cfg = _cfg(subjects=(card,))
    assert _hold(monkeypatch, cfg, {"cases": [{"id": "other", "candidate": "Harbor opens at six."}]}) == "informative_miss_unproven"
    proven = {"cases": [{"id": "informative_miss", "candidate": "The answer is not in the selected notes.", "actual": {"model_calls": 0}}]}
    assert _hold(monkeypatch, cfg, proven) == ""
    arabic = {"cases": [{"id": "informative_miss", "candidate": "الجواب ليس في الملاحظات المحددة."}]}
    assert _hold(monkeypatch, cfg, arabic) == ""
