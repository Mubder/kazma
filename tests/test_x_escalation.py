"""English and Arabic handoff criteria, with controls for attribution and urgency."""

from __future__ import annotations

import pytest

from kazma_core.x_api.escalation import escalation_for


@pytest.mark.parametrize("category,minutes,en,ar", [
    ("safety", 15, "I want to hurt myself", "أبي أنتحر"),
    ("privacy", 30, "My account was hacked!", "تهكّر حسابي"),
    ("data_loss", 30, "My conversations disappeared", "اختفت محادثاتي"),
    ("legal", 120, "I will take legal action", "برفع قضية"),
    ("official", 120, "Official inquiry", "طلب رسمي"),
    ("complaint", 240, "I have a complaint", "عندي شكوى"),
])
def test_prioritized_handoff(category, minutes, en, ar):
    for text in (en, ar):
        result = escalation_for(text, now=10)
        assert result["category"] == category
        assert result["due_at"] == 10 + minutes * 60
        assert text not in str(result)


def test_most_urgent_wins_without_joining_unrelated_messages():
    assert escalation_for("I have a complaint", "ضاعت ملفاتي")["category"] == "data_loss"
    assert escalation_for("legal", "notice") is None
    assert escalation_for("How do I search files?", "وين ألقى المحادثات؟") is None


def test_case_ownership_and_resolution_are_revision_bound_and_never_suggest_a_send(tmp_path):
    from kazma_core.x_api.reply_store import XReplyStore

    store = XReplyStore(tmp_path / "replies.db")
    assert store.claim(summon_id="765", parent_id="456", target_handle="author", summoner="caller")
    store.mark_awaiting("765", draft="", subject_id="",
                        decision={"escalation": escalation_for("my account was hacked")})
    first = store.get("765")
    notice = store.claim_notification(owner="test")
    assert "/x approve" not in notice["message"]
    assert "X needs a person" in notice["message"] and "إكس يحتاج مراجعة بشرية" in notice["message"]
    assert not store.deny_awaiting("765", expected_updated_at=first.updated_at, expected_revision=first.revision)
    assert store.handle_escalation("765", token=first.approval_token, actor="alice", resolve=False, note="")
    assert not store.handle_escalation("765", token=first.approval_token, actor="bob", resolve=False, note="")
    current = store.get("765")
    assert current.decision["escalation"]["owner"] == "alice"
    assert not store.handle_escalation("765", token=current.approval_token, actor="bob", resolve=True, note="done")
    assert not store.handle_escalation("765", token=current.approval_token, actor="alice", resolve=True, note="")
    assert store.handle_escalation("765", token=current.approval_token, actor="alice", resolve=True, note="Reviewed")
    closed = store.get("765")
    assert closed.decision["escalation"]["state"] == "resolved"
    assert closed.decision["escalation"]["note"] == "Reviewed"
    assert not closed.draft_text and not closed.tweet_id
    assert len(store.history("765")) >= 2
