"""The X incident of 7 December 2026.

A daily job could not post saved drafts. Delete cards showed only ids.
"Re-add them" was taken as delete. The re-post was stopped as a loop
(that guard is tests/test_x_incident_loop.py). A deleted post's text
stayed inside the duplicate window. Kazma said a restart was needed,
and that it could not read the owner's other chats.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "kazma-skills" / "kazma_skills" / "native" / "x_publisher" / "skill_manifest.yaml"


def test_the_delete_card_names_the_post_in_both_languages():
    from kazma_core.x_api.irreversible_card import PUBLISHED_UNDO, describe_x_card

    def _no_read(_tweet_id: str):
        raise AssertionError("a stored post is not read from X")

    card = describe_x_card(
        "x_delete_post",
        {"tweet_id": "1999000000000000001"},
        local_post=lambda _tid: {"text": "Kazma ships the studio", "created_at": 1_763_000_000},
        read_post=_no_read,
    )
    assert card is not None
    assert PUBLISHED_UNDO in card
    assert "منشور منشور: حذفه لا يمكن التراجع عنه" in card
    assert "Kazma ships the studio" in card
    assert "Language: English" in card
    assert "اللغة: الإنجليزية" in card
    assert "Posted:" in card
    assert card.strip() != "1999000000000000001"


def test_a_missing_post_is_said_and_read_once():
    from kazma_core.x_api.irreversible_card import describe_x_card

    calls: list[str] = []

    def _read(tweet_id: str):
        calls.append(tweet_id)
        return None

    card = describe_x_card(
        "x_delete_post", {"tweet_id": "42"},
        local_post=lambda _tid: None, read_post=_read,
    )
    assert calls == ["42"]
    assert card is not None
    assert "could not be read" in card
    assert "لم يُقرأ" in card
    assert card.strip() != "42"


def test_a_scheduled_cancel_names_the_draft_not_only_its_id():
    from kazma_core.x_api.irreversible_card import describe_x_card

    card = describe_x_card(
        "x_cancel_scheduled_post", {"post_id": 7},
        local_post=lambda _tid: {"text": "Friday thread", "created_at": 1_763_000_000},
    )
    assert card is not None
    assert "Friday thread" in card
    assert "Cancel a scheduled post" in card
    assert "إلغاء منشور مجدول" in card
    assert card.strip() != "7"


def test_the_chat_card_shows_that_text_not_the_bare_id():
    from kazma_core.x_api.irreversible_card import describe_x_card
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    lines = describe_x_card(
        "x_delete_post", {"tweet_id": "42"},
        local_post=lambda _tid: {"text": "the announcement", "created_at": 1_700_000_000},
        read_post=lambda _tid: None,
    )
    card = _build_approval_prompt(
        {"tool": "x_delete_post", "args": {"tweet_id": "42"}, "login_lines": lines, "card_lang": "en"},
        "thread-1",
    )
    assert "the announcement" in card["text"]
    assert "a PUBLISHED post: deleting it cannot be undone" in card["text"]


def test_readd_adds_one_line_and_a_plain_delete_does_not():
    from kazma_core.safety.card_notes import note_lines
    from kazma_core.x_api.readd_warning import readd_delete_note

    asked = [{"role": "user", "content": "Remove everything and re-add them again"}]
    note = readd_delete_note(asked, [{"name": "x_delete_post", "arguments": {"tweet_id": "1"}}])
    assert note == {"code": "readd_deletes"}
    assert note_lines([note], "en") == [
        "You asked to re-add or schedule posts; this deletes published ones."
    ]
    assert "إعادة إضافة" in note_lines([note], "ar")[0]
    arabic = readd_delete_note(
        [{"role": "user", "content": "أعد الإضافة"}],
        [{"name": "x_delete_post"}],
    )
    assert arabic == {"code": "readd_deletes"}
    assert readd_delete_note(
        [{"role": "user", "content": "please schedule the drafts"}],
        [{"name": "x_post"}],
    ) is None
    assert readd_delete_note(
        [{"role": "user", "content": "delete the post from 25 Nov"}],
        [{"name": "x_delete_post"}],
    ) is None


def test_the_skill_says_to_name_the_posts_and_ask():
    text = SKILL.read_text(encoding="utf-8")
    delete = text.split("x_delete_post:", 1)[1].split("x_schedule_post:", 1)[0]
    assert "plain yes or no" in delete
    assert "remove everything" in delete.lower()
    assert '"them"' in delete
    assert "context_info" in text
    assert "x_schedule_repost" in text


def test_an_earlier_draft_posts_from_the_daily_job(tmp_path, monkeypatch):
    from kazma_core.agent import artifacts
    from kazma_core.cron.scheduler import _fire_turn_state
    from kazma_core.safety.commitment.authorize import _resolve_proposal_backed_post
    from kazma_core.safety.commitment.proposals import bind_turn, current_turn, reset_turn

    monkeypatch.setenv("KAZMA_ARTIFACTS_DB", str(tmp_path / "agent_artifacts.db"))
    artifacts.reset_artifact_store()
    store = artifacts.get_artifact_store()
    earlier = {"thread_id": "telegram-1", "created_at": "2026-11-25T12:00:00+00:00"}
    token = bind_turn(earlier)
    try:
        payload = store.save_proposal(
            "default", "telegram-1", "tweets", ["The Friday post"],
            saved_turn=current_turn(),
        )
    finally:
        reset_turn(token)
    ref = payload["items"][0]["id"]
    state = _fire_turn_state(
        "19f157ea30bb", system="scheduled task", prompt="post the saved drafts",
        created_at="2026-12-07T15:00:29+00:00",
    )
    token = bind_turn(state)
    try:
        decision = _resolve_proposal_backed_post(
            None, "x_post", {"text": "whatever", "proposal_id": ref},
            audit=None, thread_id="cron-19f157ea30bb", tenant_id="default",
            cfg={}, source="test",
        )
    finally:
        reset_turn(token)
    assert decision.decision == "allow", decision.reason
    assert decision.rewritten_args["text"] == "The Friday post"
    # The same fire still refuses a draft it just wrote.
    token = bind_turn(state)
    try:
        fresh = store.save_proposal(
            "default", state["thread_id"], "tweets", ["Written now"],
            saved_turn=current_turn(),
        )
        refused = _resolve_proposal_backed_post(
            None, "x_post", {"text": "x", "proposal_id": fresh["items"][0]["id"]},
            audit=None, thread_id=state["thread_id"], tenant_id="default",
            cfg={}, source="test",
        )
    finally:
        reset_turn(token)
    assert refused.decision == "deny"
    artifacts.reset_artifact_store()


def test_context_info_names_the_running_build():
    from kazma_core.tools.context_cmd import context_report

    text = context_report([])
    assert "Running build:" in text
    assert "commit" in text
    assert "before saying a restart is needed" in text


def test_a_confirmed_delete_is_not_inside_the_duplicate_window(tmp_path):
    from kazma_core.x_api.publication_store import _PublicationStore

    store = _PublicationStore(tmp_path / "x_publications.db")
    base = dict(
        tenant_id="default", account_id="account", credential_revision="rev",
        text="Bring this announcement back", reply_to_id="", due_at=time.time(),
        max_day=8, max_month=80, duplicate_days=30, origin="immediate", origin_ref="",
    )
    posted = store.reserve(**base, idempotency_key="posted")
    assert store.claim(
        posted["id"], owner="owner", tenant_id="default",
        account_id="account", credential_revision="rev",
    )
    assert store.confirm(posted["id"], owner="owner", tweet_id="1999000000000000099")
    deletion = store.reserve(
        **{**base, "text": "delete", "reply_to_id": "1999000000000000099", "kind": "delete"},
        idempotency_key="delete",
    )
    assert store.claim(
        deletion["id"], owner="owner-2", tenant_id="default",
        account_id="account", credential_revision="rev",
    )
    assert store.confirm(deletion["id"], owner="owner-2", tweet_id="1999000000000000099")
    again = store.reserve(**base, idempotency_key="again")
    assert again["id"] != posted["id"]


def test_a_scheduled_repost_uses_the_post_caps_and_is_not_booked_twice(tmp_path):
    from kazma_core.x_api.publication_store import PublicationPolicyError, _PublicationStore

    store = _PublicationStore(tmp_path / "x_publications.db")
    due = time.time() + 3600
    base = dict(
        tenant_id="default", account_id="account", credential_revision="rev",
        text="Repost of 1999000000000000001", reply_to_id="1999000000000000001",
        due_at=due, max_day=1, max_month=80, duplicate_days=30, origin="schedule",
        origin_ref="", kind="repost",
    )
    first = store.reserve(**base, idempotency_key="repost-1")
    with pytest.raises(PublicationPolicyError, match="Duplicate"):
        store.reserve(**{**base, "due_at": due + 60}, idempotency_key="repost-2")
    # The one open repost fills the daily cap, the same cap a post uses.
    with pytest.raises(PublicationPolicyError, match="Daily cap"):
        store.reserve(
            **{**base, "text": "Repost of 1999000000000000002",
               "reply_to_id": "1999000000000000002", "due_at": due + 120},
            idempotency_key="repost-3",
        )
    assert first["kind"] == "repost"


@pytest.mark.asyncio
async def test_a_scheduled_photo_is_sent_as_the_media_id_already_uploaded(monkeypatch):
    from kazma_core.x_api import publication_service
    from kazma_core.x_api.publication_service import _send

    monkeypatch.setattr(publication_service, "_media_hold", lambda _meta: "")

    class _Client:
        def __init__(self) -> None:
            self.media: list[str] | None = None

        async def create_tweet(self, text: str, *, reply_to_id: str = "",
                               media_ids: list[str] | None = None, quote_tweet_id: str = "") -> dict:
            self.media = media_ids
            return {"id": "1999000000000000008"}

        async def upload_media(self, *_a, **_k):
            raise AssertionError("the fire does not upload; the photo went up at booking")

    client = _Client()
    import json
    sent = await _send(client, {
        "kind": "post", "origin": "schedule", "id": "op", "text": "with a photo",
        "reply_to_id": "", "metadata": json.dumps({"media_ids": ["4242"]}),
    })
    assert sent == "1999000000000000008"
    assert client.media == ["4242"]


@pytest.mark.asyncio
async def test_the_fire_reposts_without_uploading():
    from kazma_core.x_api.publication_service import _send

    class _Client:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def repost_post(self, user_id: str, tweet_id: str) -> str:
            self.calls.append(f"repost {user_id} {tweet_id}")
            return tweet_id

        async def upload_media(self, *_a, **_k):
            raise AssertionError("a scheduled repost does not upload at fire time")

    client = _Client()
    sent = await _send(client, {
        "kind": "repost", "account_id": "55", "reply_to_id": "1999000000000000001",
        "origin": "schedule", "id": "op", "text": "Repost of 1999000000000000001",
    })
    assert sent == "1999000000000000001"
    assert client.calls == ["repost 55 1999000000000000001"]


@pytest.mark.asyncio
async def test_a_photo_without_alt_text_is_refused_before_upload():
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_skills.native.x_publisher.tools import x_schedule_post

    with pytest.raises(RefusedBeforeEffect, match="Alt text"):
        await x_schedule_post("Hello", "2h", file_path="photo.jpg", alt_text="")


def test_a_telegram_turn_reads_the_web_chat_and_not_another_space(tmp_path, monkeypatch):
    from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
    from kazma_core.tools import own_chats
    from kazma_ui.session_manager import ChatSession, SessionManager

    manager = SessionManager(db_path=str(tmp_path / "chats.db"), backend="sqlite", spool_path=str(tmp_path / "spool.db"))
    web = ChatSession(
        session_id="web-twitter", title="Twitter", tenant_id="space-a", thread_id="web-twitter",
        messages=[
            {"role": "user", "content": "draft the announcements", "ts": "2026-11-25T10:00:00+00:00"},
            {"role": "assistant", "content": "Four posts saved.", "ts": "2026-11-25T10:01:00+00:00"},
        ],
    )
    other = ChatSession(
        session_id="web-other", title="Twitter", tenant_id="space-b", thread_id="web-other",
        messages=[{"role": "user", "content": "secret of the other space", "ts": "2026-11-25T10:00:00+00:00"}],
    )
    forgotten = ChatSession(
        session_id="web-gone", title="Old", tenant_id="space-a", thread_id="web-gone",
        messages=[{"role": "user", "content": "do not remember this", "ts": "2026-11-01T00:00:00+00:00"}],
    )
    for session in (web, other, forgotten):
        manager.put(session)
    token = set_current_tenant_id("space-a")
    monkeypatch.setattr(own_chats, "_remembered", lambda key, space: key != "web-gone")
    try:
        manager.mark_deleted("web-gone", "web-gone")
        # mark_deleted hides it; the remembered stub is the other door.
        listed = own_chats.list_chats(manager)
        titles = {row["title"] for row in listed}
        assert "Twitter" in titles
        assert all(row["id"] != "web-other" for row in listed)
        read = own_chats.read_chat("Twitter", manager)
        assert read["ok"] is True
        assert "draft the announcements" in read["text"]
        assert "secret of the other space" not in read["text"]
        assert read["text"].index("draft") < read["text"].index("Four posts")
        missing = own_chats.read_chat("web-other", manager)
        assert missing["ok"] is False
    finally:
        reset_current_tenant_id(token)
        manager.close()
