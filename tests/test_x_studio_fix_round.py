"""The review's fix round. Each case fails on the code before this commit."""

from __future__ import annotations

import pytest
from kazma_core.x_api.reply import KnowledgeGrounding, handle_summon, preview_reply
from kazma_core.x_api.reply_store import get_reply_store, reset_reply_store
from kazma_core.x_api.stance import MODE_DRAFT, SUMMON_ANYONE, ReplyConfig, Subject
from kazma_core.x_api.verification import CheckResult


def _cfg(**over) -> ReplyConfig:
    base = dict(
        enabled=True, mode=MODE_DRAFT, summoners=("balfaris",), trigger="",
        max_replies_per_day=5, max_replies_per_target_per_day=1,
        cooldown_per_thread_s=0, min_target_followers=0, poll_interval_s=600,
        subjects=(), summoner_policy=SUMMON_ANYONE,
    )
    base.update(over)
    return ReplyConfig(**base)


def _allow_search():
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.entitlement import ENTITLEMENTS_KEY
    from kazma_core.x_api.ownership import x_config_key

    with tenant_scope("default"):
        get_config_store().set(x_config_key(ENTITLEMENTS_KEY), {
            "measured_at": 1.0, "mentions": "allowed", "recent_search": "allowed",
            "stream_rules": "allowed",
        })


class _Xcfg:
    def can_post(self):
        return True

    from kazma_core.x_api.config import XCredentials
    credentials = XCredentials("k", "s", "t", "ts")
    verified_username = "KazmaAI"


def _mention(author: str, author_id: str = "9") -> dict:
    return {
        "id": "55",
        "text": "@KazmaAI nah",
        "author_id": author_id,
        "conversation_id": "44",
        "referenced_tweets": [{"type": "replied_to", "id": "44"}],
    }


def _page() -> dict:
    return {
        "data": [
            {"id": "55", "text": "@KazmaAI nah", "author_id": "9", "conversation_id": "44",
             "referenced_tweets": [{"type": "replied_to", "id": "44"}]},
            {"id": "44", "text": "a Kazma post", "author_id": "1", "conversation_id": "44"},
        ],
        "includes": {"users": [
            {"id": "9", "username": "random_user"},
            {"id": "2", "username": "balfaris"},
            {"id": "1", "username": "KazmaAI"},
        ]},
    }


@pytest.fixture
def _store(tmp_path):
    reset_reply_store(tmp_path / "replies.db")


@pytest.mark.asyncio
async def test_a_stranger_under_our_post_is_skipped_when_search_is_allowed(tmp_path, monkeypatch):
    import kazma_core.x_api.mentions_fire as mentions

    reset_reply_store(tmp_path / "replies.db")
    _allow_search()

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def get_mentions(self, uid, since_id="", start_time=""):
            return ([_mention("random_user")], {"users": [{"id": "9", "username": "random_user"}]})

        async def request_operation(self, call, auth="user"):
            return _page()

        async def get_tweet(self, tid):
            raise AssertionError("a pack must not be followed by the walk")

    async def _draft(**_k):
        raise AssertionError("an untrusted thread reply must not be drafted")

    monkeypatch.setattr(mentions, "_identity", None)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _Client)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    rows = await mentions.poll_once(cfg=_cfg(subjects=(), summoners=()))
    assert rows and rows[0]["action"] == "skipped"
    assert "own post" in rows[0]["reason"]


@pytest.mark.asyncio
async def test_a_trusted_followup_is_not_skipped_when_search_finds_our_post(tmp_path, monkeypatch):
    import kazma_core.x_api.mentions_fire as mentions

    reset_reply_store(tmp_path / "replies.db")
    _allow_search()
    drafted = {}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def get_mentions(self, uid, since_id="", start_time=""):
            tweet = _mention("balfaris", "2")
            return ([tweet], {"users": [{"id": "2", "username": "balfaris"}]})

        async def request_operation(self, call, auth="user"):
            return _page()

    async def _draft(**kwargs):
        drafted["text"] = kwargs.get("parent_text")
        return "kept"

    monkeypatch.setattr(mentions, "_identity", None)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _Client)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    rows = await mentions.poll_once(cfg=_cfg(subjects=()))
    assert rows and rows[0]["action"] == "awaiting_approval"
    assert "own post" not in rows[0].get("reason", "")


@pytest.mark.asyncio
async def test_a_refused_search_lets_the_walk_keep_the_original(tmp_path, monkeypatch):
    import kazma_core.x_api.mentions_fire as mentions
    from kazma_core.x_api.client import XApiError

    reset_reply_store(tmp_path / "replies.db")
    _allow_search()
    drafted = {}

    class _Client:
        def __init__(self, *_a, **_k):
            pass

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def get_mentions(self, uid, since_id="", start_time=""):
            tweet = {
                "id": "77",
                "text": "@KazmaAI how does it compare",
                "author_id": "2",
                "conversation_id": "10",
                "referenced_tweets": [{"type": "replied_to", "id": "44"}],
            }
            return ([tweet], {"users": [{"id": "2", "username": "balfaris"}]})

        async def request_operation(self, call, auth="user"):
            raise XApiError("no", status=403)

        async def get_tweet(self, tid):
            if tid == "44":
                return (
                    {"id": "44", "text": "our earlier reply", "author_id": "1",
                     "referenced_tweets": [{"type": "replied_to", "id": "10"}]},
                    {"users": [{"id": "1", "username": "KazmaAI"}]},
                )
            if tid == "10":
                return (
                    {"id": "10", "text": "Harbor opens at nine", "author_id": "8"},
                    {"users": [{"id": "8", "username": "northwind"}]},
                )
            raise AssertionError(tid)

    async def _draft(**kwargs):
        drafted["text"] = kwargs.get("parent_text")
        return "kept"

    monkeypatch.setattr(mentions, "_identity", None)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _Client)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    rows = await mentions.poll_once(cfg=_cfg(subjects=()))
    assert rows and rows[0]["action"] == "awaiting_approval"
    assert drafted.get("text") == "Harbor opens at nine"


def _passes(text: str) -> tuple[CheckResult, ...]:
    return tuple(CheckResult(name, "pass", "ok", text, (), ()) for name in (
        "context", "target", "stance", "evidence", "safety",
    ))


@pytest.mark.asyncio
async def test_a_composed_miss_keeps_the_position_when_the_line_does_not_fit(_store, monkeypatch):
    position = "H" * 270

    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        return position

    async def _verify(draft, subject, **_k):
        return _passes(draft[:20])

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _verify)
    support = Subject(id="harbor", match=("harbor",), side="support", target="Harbor")
    info = Subject(id="hours", match=("hours",), side="informative", target="Harbor hours", libraries=("notes",))
    res = await handle_summon(
        summon_id="long", parent_id="p", parent_text="What are Harbor hours?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(support, info), summoners=("owner",)), summon_text="@kazma",
    )
    assert res.action == "awaiting_approval"
    assert res.draft == position
    assert "The answer is not in the selected notes." not in res.draft
    assert get_reply_store().get("long").decision.get("informative_miss") is True


@pytest.mark.asyncio
async def test_a_short_composed_miss_still_carries_the_line(_store, monkeypatch):
    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        return "Harbor stays open."

    async def _verify(draft, subject, **_k):
        return _passes("Harbor stays open.")

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _verify)
    support = Subject(id="harbor", match=("harbor",), side="support", target="Harbor")
    info = Subject(id="hours", match=("hours",), side="informative", target="Harbor hours", libraries=("notes",))
    res = await handle_summon(
        summon_id="short", parent_id="p", parent_text="What are Harbor hours?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(support, info), summoners=("owner",)), summon_text="@kazma",
    )
    assert "Harbor stays open." in res.draft
    assert "The answer is not in the selected notes." in res.draft


@pytest.mark.asyncio
async def test_an_informative_evidence_fail_does_not_drop_the_position(_store, monkeypatch):
    seen = []

    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**kwargs):
        assert all(item.side != "informative" for item in kwargs.get("subjects") or ())
        return "Harbor stays open."

    async def _verify(draft, subject, **_k):
        seen.append(subject.side)
        if subject.side == "informative":
            return (CheckResult("evidence", "fail", "no notes", "Harbor stays open.", (), ()),)
        return _passes("Harbor stays open.")

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _verify)
    info = Subject(id="hours", match=("hours",), side="informative", target="Harbor hours", libraries=("notes",))
    support = Subject(id="harbor", match=("harbor",), side="support", target="Harbor")
    res = await handle_summon(
        summon_id="both", parent_id="p", parent_text="What are Harbor hours?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(info, support), summoners=("owner",)), summon_text="@kazma",
    )
    assert res.action == "awaiting_approval"
    assert "Harbor stays open." in res.draft
    assert res.draft != "The answer is not in the selected notes."
    assert seen == ["informative", "support"]


@pytest.mark.asyncio
async def test_a_pure_miss_makes_no_model_call_and_stays_a_draft(_store, monkeypatch):
    calls = {"n": 0}

    async def _notes(*_a, **_k):
        return KnowledgeGrounding()

    async def _draft(**_k):
        calls["n"] += 1
        raise AssertionError("a pure miss must not draft")

    async def _verify(*_a, **_k):
        calls["n"] += 1
        return (CheckResult("target", "fail", "no", "The answer is not in the selected notes.", (), ()),)

    monkeypatch.setattr("kazma_core.x_api.reply._knowledge_notes", _notes)
    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _verify)
    info = Subject(id="harbor", match=("harbor",), side="informative", target="Harbor", libraries=("notes",))
    res = await handle_summon(
        summon_id="miss", parent_id="p", parent_text="When does Harbor open?",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(info,), summoners=("owner",)), summon_text="@kazma",
    )
    assert calls["n"] == 0
    assert res.action == "awaiting_approval"
    assert res.draft == "The answer is not in the selected notes."
    preview_calls = {"n": 0}

    async def _preview_verify(*_a, **_k):
        preview_calls["n"] += 1
        return (CheckResult("target", "fail", "no", "x", (), ()),)

    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _preview_verify)
    preview = await preview_reply(
        parent_text="When does Harbor open?", cfg=_cfg(subjects=(info,), summoners=("owner",)),
        subject_override=info,
    )
    assert preview_calls["n"] == 0
    assert preview.action == "preview"
    assert preview.draft == "The answer is not in the selected notes."


@pytest.mark.asyncio
async def test_a_support_card_is_still_verified(_store, monkeypatch):
    seen = []

    async def _draft(**_k):
        return "Harbor stays open."

    async def _verify(draft, subject, **_k):
        seen.append(subject.side)
        return _passes("Harbor stays open.")

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", _draft)
    monkeypatch.setattr("kazma_core.x_api.verification.verify_candidate", _verify)
    support = Subject(id="harbor", match=("harbor",), side="support", target="Harbor")
    res = await handle_summon(
        summon_id="only", parent_id="p", parent_text="Harbor is late",
        parent_handle="someone", summoner="owner",
        cfg=_cfg(subjects=(support,), summoners=("owner",)), summon_text="@kazma",
    )
    assert seen == ["support"]
    assert res.action == "awaiting_approval"
    assert "not in the selected notes" not in res.draft


def test_the_miss_line_does_not_read_the_file_on_each_call(monkeypatch):
    import pathlib

    from kazma_core.x_api.acceptance import informative_miss_line

    def boom(*_a, **_k):
        raise AssertionError("the miss line read a file")

    monkeypatch.setattr(pathlib.Path, "read_text", boom)
    assert informative_miss_line("When does Harbor open?") == "The answer is not in the selected notes."
    assert informative_miss_line("متى يفتح الميناء؟") == "الجواب ليس في الملاحظات المحددة."


@pytest.mark.asyncio
async def test_put_reply_refuses_another_spaces_library(monkeypatch):
    from kazma_ui.x_reply_api import ReplyConfigBody, SubjectBody, x_reply_save

    class _Libraries:
        def get_library_for_tenant(self, library_id, _tenant):
            if library_id == "harbor-notes":
                return {"id": library_id, "archived": False}
            return None

    monkeypatch.setattr("kazma_core.stores.knowledge.get_knowledge_store", lambda: _Libraries())
    refused = await x_reply_save(ReplyConfigBody(
        expected_revision=0, enabled=False, mode="draft",
        subjects=[SubjectBody(id="harbor", match=["harbor"], side="informative", target="Harbor", libraries=["other-space"])],
    ))
    assert refused.status_code == 400
    kept = await x_reply_save(ReplyConfigBody(
        expected_revision=0, enabled=False, mode="draft",
        subjects=[SubjectBody(id="harbor", match=["harbor"], side="support", target="Harbor")],
    ))
    assert kept.status_code == 200


