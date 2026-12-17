"""Reply retries preserve their evidence and keep independent tenant claims."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from kazma_core.tenant_context import tenant_scope
from kazma_core.x_api.reply_store import XReplyStore


def claim(store, **kwargs):
    return store.claim(summon_id="123", parent_id="456", target_handle="target", summoner="owner", **kwargs)


def test_expiry_requires_specific_review_then_erases_closed_copies_across_restore(tmp_path):
    import time
    from contextlib import closing

    from kazma_core.backup.newer_kept import keep_newer
    from kazma_core.x_api import governance as gov

    current, older = tmp_path / "current.db", tmp_path / "prior.db"
    store = XReplyStore(current)
    restored = XReplyStore(older)
    later = time.time() + 31 * 86400
    for target in (store, restored):
        with tenant_scope("history-one"):
            assert claim(target, parent_text="Private question", summon_text="Private mention")
            target.mark_awaiting("123", draft="Private answer", subject_id="topic", decision={"info": "Private"})
            row = target.get("123")
            assert target.deny_awaiting("123", expected_revision=row.revision, expected_updated_at=row.updated_at,
                                       issue="tone", actor="person")
            target.suppress("a" * 64)
        with tenant_scope("history-two"):
            assert claim(target, parent_text="Keep here")
            target.mark_skipped("123", "Unrelated")
    with tenant_scope("history-one"):
        assert store.expire_history(now=later) == 0
        with pytest.raises(gov.PolicyConflict):
            gov.save_policy(gov.Controls(history_days=30), expected_revision=0, confirm_history_days=90)
        gov.save_policy(gov.Controls(history_days=30), expected_revision=0, confirm_history_days=30)
        assert not store.expire_history(now=time.time() + 29 * 86400)
        assert store.expire_history(now=later) == 1
        assert store.expire_history(now=later) == 0
        assert keep_newer("x_replies.db", older, current) == 1
        assert keep_newer("x_replies.db", older, current) == 0
    for target in (store, restored):
        with tenant_scope("history-one"):
            assert not claim(target) and not target.release("123")
            assert target.is_suppressed("a" * 64)
            target.mark_posted("123", tweet_id="111", draft="Private late writer")
            assert target.get("123") is None
            with closing(target._connect()) as conn:
                row = conn.execute("SELECT * FROM x_replies WHERE tenant_id='history-one'").fetchone()
                assert "Private" not in str(dict(row)) and not row["target_handle"] and not row["summoner"]
                assert not conn.execute("SELECT 1 FROM x_reply_history WHERE tenant_id='history-one'").fetchone()
                assert not conn.execute("SELECT 1 FROM x_notification_outbox WHERE tenant_id='history-one'").fetchone()
        with tenant_scope("history-two"):
            assert target.get("123").parent_text == "Keep here"


async def test_hourly_cleanup_protects_unresolved_outcomes_and_other_spaces(tmp_path, monkeypatch):
    import time
    from contextlib import closing

    from kazma_core.x_api import governance, publication_service, reply_store

    store = XReplyStore(tmp_path / "replies.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: store)
    monkeypatch.setattr(publication_service, "_last_history_pass", 0)
    with tenant_scope("history-active"):
        governance.save_policy(governance.Controls(history_days=90), expected_revision=0, confirm_history_days=90)
        for ident in ("open", "sending", "unknown", "posted", "pending"):
            assert store.claim(summon_id=ident, parent_id="1", summoner="user", target_handle="account")
        store.mark_awaiting("open", draft="", subject_id="")
        store.mark_awaiting("pending", draft="Review", subject_id="")
        store.mark_sending("sending", draft="Sending", subject_id="")
        store.mark_publish_failure("unknown", "lost response", outcome="unknown")
        store.mark_posted("posted", draft="Old", tweet_id="123")
        with closing(store._connect()) as conn, conn:
            conn.execute("UPDATE x_replies SET updated_at=?", (time.time() - 91 * 86400,))
            conn.execute("UPDATE x_replies SET status='skipped',decision_json=? WHERE summon_id='open'",
                         ('{"escalation":{"state":"assigned"}}',))
        await publication_service._retain_reply_history()
        assert store.get("posted") is None
        assert all(store.get(ident) for ident in ("open", "sending", "unknown", "pending"))
        monkeypatch.setattr(store, "history_tenants", lambda: pytest.fail("second pass within one hour"))
        await publication_service._retain_reply_history()


def test_same_public_mention_is_independent_per_tenant(tmp_path):
    store = XReplyStore(tmp_path / "replies.db")
    with tenant_scope("one"):
        assert claim(store)
        store.mark_awaiting("123", draft="Private one", subject_id="a")
    with tenant_scope("two"):
        assert claim(store)
        assert store.get("123").draft_text == ""
        store.mark_skipped("123", "private two")
        assert store.release("123")
    with tenant_scope("one"):
        assert store.get("123").draft_text == "Private one"
        assert store.history("123") == []


def test_retry_preserves_snapshot_and_row_identity(tmp_path):
    store = XReplyStore(tmp_path / "replies.db")
    assert claim(store, parent_text="p" * 12000, summon_text="s" * 3000)
    store.mark_awaiting("123", draft="First version", subject_id="a", decision={"checks": ["original"]})
    original = store.get("123")
    assert store.release("123")
    assert store.seen("123")
    held = store.get("123")
    assert held.status == "retry_pending"
    assert not store.claim_approval("123", expected_updated_at=original.updated_at, expected_revision=original.revision)
    assert store.history("123")[0]["record"]["draft_text"] == "First version"
    assert store.history("123")[0]["record"]["decision_json"] == '{"checks": ["original"]}'
    assert len(original.parent_text) == 12000
    assert len(original.summon_text) == 3000
    assert claim(store)
    current = store.get("123")
    assert (current.id, current.created_at) == (original.id, original.created_at)
    assert current.attempt_no == 2
    assert current.draft_text == "" and current.decision == {}
    assert not claim(store)


def test_two_store_instances_only_reopen_and_claim_once(tmp_path):
    first = XReplyStore(tmp_path / "replies.db")
    second = XReplyStore(tmp_path / "replies.db")
    assert claim(first)
    first.mark_skipped("123", "original")
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda s: s.release("123"), [first, second])) == [False, True]
        assert sorted(pool.map(claim, [first, second])) == [False, True]
    assert len(first.history("123")) == 1
    assert first.get("123").attempt_no == 2


def test_legacy_unique_migration_preserves_rows_and_sequence(tmp_path):
    from kazma_core.x_api.reply_store import _CREATE

    path = tmp_path / "legacy.db"
    legacy = _CREATE.replace("summon_id TEXT NOT NULL,", "summon_id TEXT NOT NULL UNIQUE,")
    legacy = legacy.replace(",\n    UNIQUE (tenant_id, summon_id)", "")
    with sqlite3.connect(path) as conn:
        conn.executescript(legacy)
        conn.execute("INSERT INTO x_replies (id, summon_id, created_at, updated_at) VALUES (70, '123', 1, 2)")
        conn.execute("INSERT INTO x_replies (id, summon_id, created_at, updated_at) VALUES (90, 'gone', 1, 2)")
        conn.execute("DELETE FROM x_replies WHERE id = 90")
    store = XReplyStore(path)
    assert store.get("123").id == 70
    assert store.get("123").updated_at == 2
    with tenant_scope("other"):
        assert claim(store)
        assert store.get("123").id > 90
    XReplyStore(path)  # A second boot is a no-op.
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_unknown_and_archived_attempts_cannot_reopen(tmp_path):
    store = XReplyStore(tmp_path / "replies.db")
    assert claim(store)
    store.mark_publish_failure("123", "lost response", outcome="unknown")
    assert not store.release("123")
    assert store.history("123") == []
    store.forget("123")
    assert not claim(store)


@pytest.mark.parametrize("kind", ["sending", "unknown", "case", "declined"])
async def test_archive_action_keeps_open_work_visible_and_hides_archived_history(tmp_path, monkeypatch, kind):
    from kazma_core.x_api import reply_store
    from kazma_core.x_api.escalation import escalation_for
    from kazma_core.x_api.reply import forget_summon

    store = XReplyStore(tmp_path / "replies.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: store)
    assert claim(store)
    decision = {"escalation": escalation_for("official inquiry")} if kind == "case" else {}
    store.mark_awaiting("123", draft="" if decision else "Reviewed", subject_id="", decision=decision)
    row = store.get("123")
    if kind == "declined":
        assert store.deny_awaiting("123", expected_updated_at=row.updated_at, expected_revision=row.revision)
        assert store.history("123")
    elif kind != "case":
        assert store.claim_approval("123", expected_updated_at=row.updated_at, expected_revision=row.revision)
        if kind == "unknown":
            store.mark_publish_failure("123", "lost", outcome="unknown")
    current = store.get("123")
    result = await forget_summon("123", approval_token=current.approval_token)
    assert result.ok == current.can_archive == (kind == "declined")
    assert store.seen("123")
    if result.ok:
        assert not store.history("123") and store.get("123") is None
        assert store.get("123", include_archived=True).draft_text == "Reviewed"
    else:
        assert store.get("123").status == current.status


def test_cursor_is_bound_to_account_and_tenant_without_adopting_legacy(tmp_path):
    store = XReplyStore(tmp_path / "replies.db")
    store.set_since_id("legacy-boundary")
    assert store.get_since_id(account_id="1") == ""
    store.set_since_id("new-boundary", account_id="1")
    assert store.get_since_id(account_id="2") == ""
    assert store.get_since_id(account_id="1") == "new-boundary"
    with tenant_scope("other"):
        assert store.get_since_id(account_id="1") == ""


def test_x_role_separates_policy_and_credentials_from_review():
    from kazma_core.security.platform_rbac import role_allows

    for path, method in (("/api/x/reply", "PUT"), ("/api/x/credentials", "POST"), ("/api/x/disconnect", "POST")):
        assert not role_allows("operator", path, method)
        assert not role_allows("viewer", path, method)
        assert role_allows("admin", path, method)
    assert role_allows("operator", "/api/x/reply/approve", "POST")
    assert not role_allows("viewer", "/api/x/reply/approve", "POST")
