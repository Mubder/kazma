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
    for tenant in ("first", "second"):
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
        assert "second" not in str(day) and "asker" not in str(day)
        later = briefing(now=now + 90000)
        assert later["awaiting"] == 1 and not later["gaps"] and not later["received"]
        assert not later["next_due"] and not later["upcoming"]
