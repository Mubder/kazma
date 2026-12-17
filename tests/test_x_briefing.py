"""A summary belongs to the bound X space and excludes archived conversations."""

from __future__ import annotations

import time

import pytest
from kazma_core.tenant_context import tenant_scope
from kazma_core.x_api.briefing import briefing


def test_daily_briefing_separates_current_work_from_daily_counts_and_other_spaces(tmp_path, monkeypatch):
    from kazma_core.x_api import publication_store, reply_store

    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    posts = publication_store._PublicationStore(tmp_path / "posts.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    monkeypatch.setattr(publication_store, "get_publication_store", lambda: posts)
    now = time.time()
    for tenant in ("first", "other-space-private"):
        with tenant_scope(tenant):
            assert briefing(now=now)["received"] == 0
            assert replies.claim(summon_id="1", parent_id="0", target_handle="target", summoner="asker")
            replies.mark_awaiting("1", draft="", subject_id=tenant, decision={
                "informative_miss": True,
                "escalation": {"category": "privacy", "priority": "urgent", "due_at": now - 10},
            })
            posts.reserve(tenant_id=tenant, account_id="123", credential_revision="creds",
                          idempotency_key="k", text=tenant, reply_to_id="", due_at=now + 1800,
                          max_day=5, max_month=10, duplicate_days=1, origin="schedule")
    with tenant_scope("first"):
        day = briefing(now=now + 1)
        assert day["awaiting"] == day["received"] == day["escalations"] == day["overdue"] == 1
        assert day["gaps"] == [{"subject_id": "first", "n": 1}]
        assert day["upcoming"] == 1 and day["next_due"][0]["text"] == "first"
        assert "other-space-private" not in str(day) and "asker" not in str(day)
        later = briefing(now=now + 90000)
        assert later["awaiting"] == 1 and not later["gaps"] and not later["received"]
        assert not later["next_due"] and not later["upcoming"]


def test_editorial_numbers_use_visible_decisions_and_preserve_unknown_costs(tmp_path, monkeypatch):
    from kazma_core.x_api import publication_store, reply_store

    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    posts = publication_store._PublicationStore(tmp_path / "posts.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    monkeypatch.setattr(publication_store, "get_publication_store", lambda: posts)
    with tenant_scope("other"):
        assert not briefing()["editorial"]["calls"]
    with tenant_scope("daily"):
        assert briefing()["editorial"]["mean_seconds"] is None
        for sid, usage in [("legacy", {"calls": 3}), ("new", {"calls": 2, "failed_calls": 0,
                            "known_cost_usd": 0.5, "unpriced_calls": 1, "output_tokens": 19})]:
            assert replies.claim(summon_id=sid, parent_id="post", target_handle="p", summoner="operator")
            replies.mark_awaiting(sid, draft="answer", subject_id="topic", decision={"usage": usage})
            if sid == "legacy":
                assert briefing()["editorial"]["known_cost_usd"] is None
        rec = replies.get("new")
        assert replies.claim_approval("new", expected_updated_at=rec.updated_at, expected_revision=rec.revision)
        replies.mark_posted("new", tweet_id="71")
        insight = briefing()["editorial"]
        assert insight["calls"] == 5 and insight["unpriced"] == 4
        assert insight["known_cost_usd"] == 0.5 and insight["tokens"] == 19
        assert insight["mean_seconds"] >= 0 and insight["answered"] == insight["approved"] == 1
        assert replies.forget("legacy")
        assert briefing()["editorial"]["calls"] == 2
    with tenant_scope("other"):
        assert not briefing()["editorial"]["approved"] and not briefing()["editorial"]["calls"]


def test_only_an_explicit_draft_decline_counts_as_editorial_feedback(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.x_api import publication_store, reply_store
    from kazma_ui.x_reply_api import protected_router, router

    store = reply_store.XReplyStore(tmp_path / "replies.db")
    pubs = publication_store._PublicationStore(tmp_path / "publications.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: store)
    monkeypatch.setattr(publication_store, "get_publication_store", lambda: pubs)
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    headers = {"X-Requested-With": "XMLHttpRequest"}
    with tenant_scope("default"), TestClient(app) as client:
        assert store.claim(summon_id="456", parent_id="123", target_handle="author", summoner="tester")
        store.mark_awaiting("456", draft="صباح الخير", subject_id="topic", decision={"review_issue": "facts"})
        body = {"summon_id": "456", "approval_token": store.get("456").approval_token}
        url = "/api/x/reply/deny"
        assert client.post(url, json={**body, "issue": "free text"}, headers=headers).status_code == 422
        assert not briefing()["editorial"]["facts"]
        assert client.post(url, json={**body, "issue": "language"}, headers=headers).json()["ok"]
        assert not client.post(url, json={**body, "issue": "tone"}, headers=headers).json()["ok"]
        assert client.get("/api/x/reply/history/456").json()["rows"][0]["issue"] == "language"
        report = briefing()["editorial"]
        assert report["language"] == report["denied"] == 1
        assert report["facts"] == report["tone"] == 0
        with tenant_scope("other"):
            assert not briefing()["editorial"]["language"]
        assert store.forget("456")
        assert not briefing()["editorial"]["language"]


@pytest.mark.parametrize("changed", ["none", "account", "revoked", "late", "unconfirmed"])
async def test_chat_briefing_needs_owner_opt_in_and_cannot_repeat_after_loss(tmp_path, monkeypatch, changed):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from kazma_core.observability import ops_alerts
    from kazma_core.x_api import briefing as daily
    from kazma_core.x_api import config, governance, notifications, publication_store, reply_store

    now = [datetime(2030, 1, 2, 9, 0, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(daily, "time", SimpleNamespace(time=lambda: now[0]))
    cfg = SimpleNamespace(account_id="721", enabled=True, restore_paused=False)
    monkeypatch.setattr(config, "get_x_config", lambda: cfg)
    pubs = publication_store._PublicationStore(tmp_path / "publications.db")
    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    monkeypatch.setattr(publication_store, "get_publication_store", lambda: pubs)
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    messages = []

    async def fake_delivery(message):
        messages.append(message)
        return changed != "unconfirmed"

    monkeypatch.setattr(ops_alerts, "deliver_acknowledged", fake_delivery)
    controls = governance.Controls(daily_at="12:00", daily_account="721", zone="Asia/Kuwait")
    with tenant_scope("other"):
        with pytest.raises(governance.PolicyConflict):
            governance.save_policy(controls, expected_revision=0)
        daily._queue_daily()
    with tenant_scope("default"):
        daily._queue_daily()
        assert pubs.claim_notification(owner="test") is None
        governance.save_policy(controls, expected_revision=0)
        with tenant_scope("other"):
            daily.prepare_owner_briefing()
        assert pubs.claim_notification(owner="test") is None
        assert replies.claim(summon_id="1", parent_id="2", summoner="private-name", target_handle="user",
                             parent_text="private original text")
        daily._queue_daily()
        daily._queue_daily()
        if changed == "account":
            cfg.account_id = "722"
        elif changed == "revoked":
            governance.save_policy(governance.Controls(), expected_revision=1)
        elif changed == "late":
            now[0] += 901
        assert await notifications._drain_store(pubs) == int(changed == "none")
        daily._queue_daily()
        assert await notifications._drain_store(pubs) == 0
    assert len(messages) == int(changed in ("none", "unconfirmed"))
    for message in messages:
        assert "Daily briefing" in message and "الموجز اليومي" in message and "private" not in message


def test_late_evening_briefing_keeps_the_approved_date_across_midnight(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from kazma_core.x_api import briefing as daily
    from kazma_core.x_api import config, governance

    cfg = SimpleNamespace(account_id="721", enabled=True, restore_paused=False)
    monkeypatch.setattr(config, "get_x_config", lambda: cfg)
    with tenant_scope("default"):
        governance.save_policy(governance.Controls(daily_at="23:59", daily_account="721"), expected_revision=0)
        start = datetime(2030, 1, 2, 23, 59, tzinfo=timezone.utc).timestamp()
        assert daily._daily_key(start - 60) == daily._daily_key(start + 900) == ""
        assert daily._daily_key(start) == daily._daily_key(start + 120) == "daily:721:2030-01-02"
