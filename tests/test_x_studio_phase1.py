"""X Studio subjects: Objective, composed sides, and Informative notes.

Neutral names only (Harbor, Northwind). These cases fail on the old
silence / emoji-side / catch-all product.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.x_api.context import ContextSnapshot
from kazma_core.x_api.reply import KnowledgeGrounding, handle_summon
from kazma_core.x_api.reply_store import reset_reply_store
from kazma_core.x_api.routing import route_subject
from kazma_core.x_api.stance import MODE_DRAFT, ReplyConfig, Subject


def _cfg(**over) -> ReplyConfig:
    base = dict(
        enabled=True, mode=MODE_DRAFT, summoners=("owner",), trigger="",
        max_replies_per_day=5, max_replies_per_target_per_day=1,
        cooldown_per_thread_s=0, min_target_followers=0, poll_interval_s=600,
        subjects=(),
    )
    base.update(over)
    return ReplyConfig(**base)


def _harbor(**over) -> Subject:
    values = dict(id="harbor", match=("harbor",), side="support", target="Harbor", view="")
    values.update(over)
    return Subject(**values)


@pytest.fixture
def _store(tmp_path):
    reset_reply_store(tmp_path / "x_replies.db")
    yield
    reset_reply_store(tmp_path / "x_replies_after.db")


@pytest.mark.asyncio
async def test_support_does_not_search_notes(monkeypatch, _store):
    async def _notes(*_a, **_k):
        raise AssertionError("Support must not search notes")

    async def _draft(*, subject, **_k):
        return "Harbor stays open."

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    res = await handle_summon(
        summon_id="s1", parent_id="p1", parent_text="Harbor is a mess",
        parent_handle="someone", summoner="owner", target_followers=10,
        cfg=_cfg(subjects=(_harbor(),), use_knowledge=True),
        summon_text="@kazma",
    )
    assert res.action == "awaiting_approval"
    assert res.subject_id == "harbor"


@pytest.mark.asyncio
async def test_two_targets_are_one_draft(monkeypatch, _store):
    support = _harbor()
    against = Subject(id="northwind", match=("northwind",), side="against", target="Northwind")
    seen = {}

    async def _draft(*, subject, subjects=None, **_k):
        seen["ids"] = tuple(item.id for item in (subjects or (subject,)))
        return "both"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    res = await handle_summon(
        summon_id="s2", parent_id="p2", parent_text="Harbor and Northwind",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(support, against)), summon_text="@kazma",
    )
    assert res.action == "awaiting_approval"
    assert seen["ids"] == ("harbor", "northwind")
    from kazma_core.x_api.reply import _build_prompt

    text = _build_prompt(support, "Harbor and Northwind", "t", "dry", subjects=(support, against))[0]["content"]
    assert "FOR Harbor" in text and "AGAINST Northwind" in text
    assert "balanced" not in text.lower()


@pytest.mark.asyncio
async def test_emoji_does_not_choose_a_side(monkeypatch, _store):
    seen = {}

    async def _draft(*, subject, mood="", **_k):
        seen["id"] = subject.id
        seen["side"] = subject.side
        seen["mood"] = mood or subject.mood
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    res = await handle_summon(
        summon_id="s3", parent_id="p3", parent_text="a timetable slipped",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(_harbor(),)), summon_text="@kazma \U0001F602",
    )
    assert res.subject_id == ""
    assert seen["id"] == "objective" and seen["side"] == ""
    assert seen["mood"] == "roast"


@pytest.mark.asyncio
async def test_a_chip_only_in_the_summon_matches(monkeypatch, _store):
    seen = {}

    async def _draft(*, subject, **_k):
        seen["id"] = subject.id
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    res = await handle_summon(
        summon_id="s4", parent_id="p4", parent_text="the timetable slipped",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(_harbor(),)), summon_text="@kazma what about Harbor",
    )
    assert res.action == "awaiting_approval" and seen["id"] == "harbor"


@pytest.mark.asyncio
async def test_a_chip_only_in_a_third_string_does_not_match(monkeypatch, _store):
    """The transcript is not match text. Concatenating it would hit the chip."""
    seen = {}

    async def _draft(*, subject, **_k):
        seen["id"] = subject.id
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    harbor = _harbor()
    res = await handle_summon(
        summon_id="s5", parent_id="p5", parent_text="the timetable slipped",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(harbor,)), summon_text="@kazma",
        context=ContextSnapshot(source_id="p5", text="Harbor is late", author_handle="someone"),
    )
    assert res.subject_id == "" and seen["id"] == "objective"
    joined = "the timetable slipped @kazma Harbor is late"
    assert route_subject(joined, (harbor,)).state == "ready"


@pytest.mark.asyncio
async def test_informative_miss_does_not_call_the_drafter(monkeypatch, _store):
    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        raise AssertionError("an empty index must not call the drafter")

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    info = Subject(id="harbor", match=("harbor",), side="informative", target="Harbor", libraries=("notes",))
    res = await handle_summon(
        summon_id="s6", parent_id="p6", parent_text="When does Harbor open?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(info,)), summon_text="@kazma",
    )
    assert res.action == "awaiting_approval"
    assert res.draft == "The answer is not in the selected notes."


def test_two_libraries_never_query_a_third(monkeypatch):
    from kazma_core.x_api.reply import _knowledge_notes_sync

    seen = {}

    class _Idx:
        def search_all_sync(self, _q, ids, top_k=3):
            seen["ids"] = list(ids)
            seen["top_k"] = top_k
            return []

        nearest_sync = search_all_sync

    class _Store:
        def get_library_for_tenant(self, lib, _tenant):
            if lib == "archived-lib":
                return {"id": lib, "archived": True, "chunk_count": 1}
            if lib in ("harbor", "northwind"):
                return {"id": lib, "archived": False, "chunk_count": 2}
            return None

        def get_chunks_by_ids(self, _ids):
            return {}

    monkeypatch.setattr("kazma_core.stores.knowledge_index.get_knowledge_index", lambda: _Idx())
    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: _Store())
    _knowledge_notes_sync("Harbor hours", libraries=("harbor", "other", "northwind", "archived-lib"))
    assert seen["ids"] == ["harbor", "northwind"]
    assert seen["top_k"] == 8


@pytest.mark.asyncio
async def test_legacy_scope_still_drafts(monkeypatch, _store):
    async def _draft(**_k):
        return "draft"

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    card = _harbor(scope="Only the harbor office", exceptions=("strikes",))
    res = await handle_summon(
        summon_id="s7", parent_id="p7", parent_text="Harbor is closed",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(card,)), summon_text="@kazma",
    )
    assert res.action == "awaiting_approval" and res.subject_id == "harbor"


def test_save_refuses_a_library_from_another_space(monkeypatch):
    from kazma_ui.x_reply_api import protected_router, router

    class _Store:
        def get_library_for_tenant(self, _lib, _tenant):
            return None

    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: _Store())
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    body = {"subjects": [{
        "id": "harbor", "match": ["harbor"], "side": "informative",
        "target": "Harbor", "libraries": ["not-in-this-space"],
    }]}
    with TestClient(app) as client:
        saved = client.put(
            "/api/x/reply/subjects", json=body,
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    assert saved.status_code == 400
    assert "not in this space" in saved.text


def test_a_non_admin_cannot_save_subjects():
    from kazma_ui.x_reply_api import protected_router

    app = FastAPI()
    app.include_router(protected_router)
    with TestClient(app) as client:
        with patch("kazma_ui.auth.get_kazma_secret", return_value="secret"):
            with patch("kazma_ui.auth.is_authenticated", return_value=True):
                with patch("kazma_ui.auth.get_request_principal", return_value={"role": "viewer"}):
                    saved = client.put(
                        "/api/x/reply/subjects", json={"subjects": []},
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
    assert saved.status_code == 403
    assert "Admin role required" in saved.text


def test_subject_placeholders_are_neutral():
    root = Path(__file__).resolve().parent.parent
    guide = (root / "docs" / "docs" / "guide" / "x-auto-reply.md").read_text(encoding="utf-8")
    page = (root / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").read_text(encoding="utf-8")
    start = page.index('id="xs-subjects"')
    block = guide + page[start:start + 2500]
    for word in ("Iran", "Kuwait", "IRGC", "Washington", "USA"):
        assert word not in block


def test_arabic_miss_follows_the_mention():
    from kazma_core.x_api.acceptance import informative_miss_line

    assert informative_miss_line("When does Harbor open?") == "The answer is not in the selected notes."
    assert informative_miss_line("متى يفتح المرفأ؟") == "الجواب ليس في الملاحظات المحددة."
