"""A summary belongs to the bound X space and excludes archived conversations."""

from __future__ import annotations

import time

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
