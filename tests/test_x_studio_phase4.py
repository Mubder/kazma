"""Attended quote-posts and media. Nothing new posts from auto mode.

Fixtures only. No live X call. Neutral names (Harbor, Northwind).
"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_PENDING = "disabled_pending_capability_verification"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from kazma_core.x_api import config, ledger, publication_service, schedule
    from kazma_core.x_api.config import XConfig, XCredentials
    from kazma_core.x_api.publication_store import get_publication_store

    cfg = XConfig(
        enabled=True, credentials=XCredentials("k", "s", "t", "ts"), handle="harbor",
        account_id="123", max_posts_per_day=8, max_posts_per_month=40,
        max_mentions=2, max_cashtags=1, max_hashtags=4, max_chars=280,
        duplicate_window_days=30, kill_switch=False,
    )
    state = {"cfg": cfg, "calls": [], "error": None}
    monkeypatch.setattr(config, "get_x_config", lambda: state["cfg"])
    monkeypatch.setattr(ledger, "get_ledger", lambda: ledger.XPostLedger(tmp_path / "posts.db"))
    monkeypatch.setattr(schedule, "get_x_scheduled_store", lambda: schedule.XScheduledStore(tmp_path / "schedule.db"))

    class Client:
        async def create_tweet(self, text, *, reply_to_id="", media_ids=None, quote_tweet_id=""):
            state["calls"].append({
                "text": text,
                "reply_to_id": reply_to_id,
                "media_ids": list(media_ids or []),
                "quote_tweet_id": quote_tweet_id or "",
            })
            if state["error"]:
                raise state["error"]
            return {"id": "901"}

    monkeypatch.setattr(publication_service, "_client", lambda _cfg: Client())
    return publication_service, get_publication_store(), state


def _allow_media() -> None:
    from kazma_core.x_api.capabilities import probe_media
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.media_receipts import _finish, _start

    class Stub:
        def media_capability_probe(self) -> str:
            return "allowed"

    probe_media(Stub())
    cfg = get_x_config()
    claim = _start(cfg, b"harbor photo", "tweet_image", "The harbor")
    _finish(cfg, claim, {"media_id": "555", "expires_after_secs": 3600})


async def test_an_unknown_quote_post_is_not_retried(world):
    from kazma_core.x_api.booking import publish_x_post
    from kazma_core.x_api.client import XApiError

    service, store, state = world
    state["error"] = XApiError("Response lost", outcome="unknown")
    ok, first = await publish_x_post(
        text="Harbor notes the Northwind post",
        reply_to_id="",
        quote_tweet_id="333333333",
        idempotency_key="quote-unknown",
    )
    assert not ok and first["posted"] is None and first["state"] == "outcome_unknown"
    assert first["retry_allowed"] is False
    await publish_x_post(
        text="Harbor notes the Northwind post",
        quote_tweet_id="333333333",
        idempotency_key="quote-unknown",
    )
    assert len(state["calls"]) == 1
    call = state["calls"][0]
    assert call["quote_tweet_id"] == "333333333"
    assert call["reply_to_id"] == ""
    row = store.get(first["operation_id"], tenant_id="default")
    assert row["state"] == "outcome_unknown"
    assert service is not None


async def test_an_unknown_media_reply_is_not_retried(world):
    from kazma_core.x_api.client import XApiError

    service, _, state = world
    _allow_media()
    state["error"] = XApiError("Response lost", outcome="unknown")
    ok, first = await service.publish(
        text="Harbor replies with a photo",
        reply_to_id="111111111",
        idempotency_key="media-unknown",
        metadata={"media_ids": ["555"]},
    )
    assert not ok and first["state"] == "outcome_unknown" and first["retry_allowed"] is False
    await service.publish(
        text="Harbor replies with a photo",
        reply_to_id="111111111",
        idempotency_key="media-unknown",
        metadata={"media_ids": ["555"]},
    )
    assert len(state["calls"]) == 1
    assert state["calls"][0]["media_ids"] == ["555"]
    assert state["calls"][0]["reply_to_id"] == "111111111"


async def test_media_stays_off_until_the_capability_check_allows_it(world):
    service, store, state = world
    ok, payload = await service.publish(
        text="Harbor would attach a photo",
        idempotency_key="media-held",
        metadata={"media_ids": ["555"]},
    )
    assert not ok and payload["outcome"] == "not_sent" and state["calls"] == []
    assert store.list_operations(tenant_id="default") == []
    _allow_media()
    ok, payload = await service.publish(
        text="Harbor attaches a photo",
        idempotency_key="media-go",
        metadata={"media_ids": ["555"]},
    )
    assert ok and state["calls"][0]["media_ids"] == ["555"]


async def test_a_quote_of_a_non_mention_keeps_the_mention_as_the_reply(world, tmp_path, monkeypatch):
    from kazma_core.x_api import reply_store, stance
    from kazma_core.x_api.approval import capture_basis
    from kazma_core.x_api.consent import mention_facts
    from kazma_core.x_api.reply import reply_target_id

    service, _, state = world
    mention, other = "111111111", "222222222"
    assert reply_target_id(mention, other) == mention
    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    cfg = replace(stance.get_reply_config(), summoners=())
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    text = "Harbor answers the mention and quotes the other post"
    replies.claim(summon_id=mention, parent_id=other, target_handle="northwind", summoner="stranger",
                  recipient=mention_facts({"author_id": "22"}, account_id="123", handle="harbor"))
    replies.mark_awaiting(mention, draft=text, subject_id="card", decision={"approval_basis": capture_basis(cfg)})
    row = replies.get(mention)
    assert replies.claim_approval(mention, expected_updated_at=row.updated_at, expected_revision=row.revision)

    refused, payload = await service.publish(
        text=text, reply_to_id=other, idempotency_key="bad-target", origin="reply",
        metadata={"summon_id": mention, "quote_tweet_id": other},
    )
    assert not refused and payload["outcome"] == "not_sent" and state["calls"] == []

    ok, _payload = await service.publish(
        text=text, reply_to_id=mention, idempotency_key="good-target", origin="reply",
        metadata={"summon_id": mention, "quote_tweet_id": other},
    )
    assert ok and len(state["calls"]) == 1
    assert state["calls"][0]["reply_to_id"] == mention
    assert state["calls"][0]["quote_tweet_id"] == other


def test_blank_alt_text_never_starts_an_upload(monkeypatch):
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_core.x_api.config import XConfig, XCredentials
    from kazma_skills.native.x_publisher.tools import x_upload_media

    calls: list[str] = []

    async def fake(self, method, path, **_kw):
        calls.append(path)
        return {"data": {"id": "1"}}

    monkeypatch.setattr(XClient, "_request", fake)
    client = XClient(XConfig(
        enabled=True, credentials=XCredentials("k", "s", "t", "ts"), handle="harbor",
        max_posts_per_day=8, max_posts_per_month=40, max_mentions=2, max_cashtags=1,
        max_hashtags=4, max_chars=280, duplicate_window_days=30, kill_switch=False,
    ).credentials)
    with pytest.raises(XApiError):
        asyncio.run(client.upload_media(b"png", media_type="image/png", category="tweet_image", alt_text="  "))
    assert calls == []
    with pytest.raises(RefusedBeforeEffect) as caught:
        asyncio.run(x_upload_media("harbor.png", alt_text=""))
    assert "Alt text" in str(caught.value)


def test_post_delete_and_upload_stay_off_x_api_act():
    from kazma_core.x_api.operations import operation

    for name in ("createPosts", "deletePosts", "mediaUpload", "initializeMediaUpload"):
        found = operation(name)
        assert found is not None and found.kind == "refused"


def test_health_media_stays_pending_until_a_stub_allows_it():
    from kazma_core.x_api.capabilities import CAPABILITIES_KEY, media_capability, probe_media
    from kazma_core.x_api.health import health_snapshot
    from kazma_core.settings_restore import RUNTIME, classify
    from kazma_core.settings_scope import SPACE, _scope_of_key

    assert media_capability() == _PENDING
    assert health_snapshot()["capabilities"]["media"] == _PENDING
    assert health_snapshot()["capabilities"]["analytics"] == _PENDING
    assert probe_media(None)["media"] == _PENDING

    class Stub:
        def media_capability_probe(self) -> str:
            return "allowed"

    assert probe_media(Stub())["media"] == "allowed"
    snap = health_snapshot()["capabilities"]
    assert snap["media"] == "allowed"
    assert snap["analytics"] == _PENDING
    assert classify(CAPABILITIES_KEY) == RUNTIME
    assert _scope_of_key(CAPABILITIES_KEY) == SPACE


def test_the_public_ceiling_stays_280_until_note_writes_are_verified(monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.capabilities import CAPABILITIES_KEY, prompt_length_rule
    from kazma_core.x_api.config import XConfig, XCredentials, get_x_config
    from kazma_core.x_api.ownership import x_config_key
    from kazma_core.x_api.policy import evaluate_post
    from kazma_core.x_api.reply import _build_prompt
    from kazma_core.x_api.stance import objective_subject

    wide = replace(
        get_x_config(), enabled=True, credentials=XCredentials("k", "s", "t", "ts"),
        handle="harbor", account_id="123", max_chars=4000, kill_switch=False,
    )
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: wide)
    monkeypatch.setattr("kazma_core.x_api.policy.get_x_config", lambda: wide)
    held = evaluate_post("a" * 300, cfg=wide, check_history=False)
    assert held.allow is False and "280" in held.reason
    prompt = _build_prompt(objective_subject(), "Harbor posted", "northwind")[0]["content"]
    assert "- 280 characters maximum. Shorter lands harder." in prompt
    assert prompt_length_rule() == "- 280 characters maximum. Shorter lands harder."

    get_config_store().set(x_config_key(CAPABILITIES_KEY), {
        "measured_at": 1.0, "media": _PENDING, "note_writes": "verified",
    })
    opened = evaluate_post("a" * 300, cfg=wide, check_history=False)
    assert opened.allow is True
    assert "4000" in prompt_length_rule()


def test_auto_publish_does_not_pass_quote_or_media():
    tree = ast.parse((ROOT / "kazma-core" / "kazma_core" / "x_api" / "reply.py").read_text(encoding="utf-8"))
    seen = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name != "publish_x_post":
            continue
        seen += 1
        assert "quote_tweet_id" not in [kw.arg for kw in node.keywords]
        assert "media_ids" not in [kw.arg for kw in node.keywords]
        for kw in node.keywords:
            if kw.arg == "metadata" and isinstance(kw.value, ast.Dict):
                keys = [key.value for key in kw.value.keys if isinstance(key, ast.Constant)]
                assert "quote_tweet_id" not in keys and "media_ids" not in keys
    assert seen >= 1


def test_studio_like_repost_and_bookmark_do_not_call_the_write():
    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS

    js = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "x_studio.js").read_text(encoding="utf-8")
    html = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "docs" / "guide" / "x-auto-reply.md").read_text(encoding="utf-8")
    for operation_id in ("likePost", "repostPost", "createUsersBookmark", "fillAttended", "x_api_act"):
        assert operation_id not in js and operation_id not in html
    assert "quote_tweet_id" in js and "composeMode" in js
    for key in (
        "x_studio.compose_quote", "x_studio.media_pending", "x_studio.new_post",
        "x_studio.continue_thread", "x_studio.posting_as", "x_studio.review_changed",
    ):
        row = TRANSLATIONS[key]
        assert row["en"] and row["ar"] and row["en"] != row["ar"]
    assert "Harbor" in guide and "Northwind" in guide
    assert "اقتباس" in guide
    assert "poll voting" not in js.lower() and "votePoll" not in js
