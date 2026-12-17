"""Network-write invariants through the real shared service and real databases."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    from kazma_core.x_api import config, ledger, publication_service, schedule
    from kazma_core.x_api.config import XConfig, XCredentials
    from kazma_core.x_api.publication_store import get_publication_store

    cfg = XConfig(enabled=True, credentials=XCredentials("k", "s", "t", "ts"), handle="kazma",
                  account_id="123", max_posts_per_day=2, max_posts_per_month=10,
                  max_mentions=2, max_cashtags=1, max_hashtags=4, max_chars=280,
                  duplicate_window_days=30, kill_switch=False)
    state = {"cfg": cfg, "calls": [], "error": None, "wait": None, "entered": None}
    posts = ledger.XPostLedger(tmp_path / "posts.db")
    scheduled = schedule.XScheduledStore(tmp_path / "schedule.db")
    monkeypatch.setattr(config, "get_x_config", lambda: state["cfg"])
    monkeypatch.setattr(ledger, "get_ledger", lambda: posts)
    monkeypatch.setattr(schedule, "get_x_scheduled_store", lambda: scheduled)

    class Client:
        async def create_tweet(self, text, *, reply_to_id=""):
            state["calls"].append((text, reply_to_id))
            if state["entered"] is not None:
                state["entered"].set()
            if state["wait"]:
                await state["wait"].wait()
            if state["error"]:
                raise state["error"]
            return {"id": str(900 + len(state["calls"]))}

    monkeypatch.setattr(publication_service, "_client", lambda cfg: Client())
    return publication_service, get_publication_store(), posts, scheduled, state


async def test_legacy_policy_checks_record_only_bilingual_hold_categories(env, tmp_path, monkeypatch):
    from kazma_core.x_api import audit
    from kazma_core.x_api.approval import binding_hold, evidence_binding_hold
    from kazma_core.x_api.governance import REASONS

    service, _, _, _, state = env
    store = audit.XAuditLog(tmp_path / "audit.db")
    monkeypatch.setattr(audit, "_audit", store)
    assert binding_hold(None) == REASONS["approval"]
    assert evidence_binding_hold({"checks": [{"check": "evidence", "claims": [
        {"kind": "fact", "source_ids": ["missing"]}]}]}) == REASONS["source_access"]
    assert not (await service.publish(text="Private @one @two @three"))[0]
    assert not (await service.publish(text="Private", metadata={"studio_review": ("999", "Private")}))[0]
    row = service._reserve(state["cfg"], text="Private", reply_to_id="", due_at=time.time() - 400,
                           idempotency_key="held", origin="schedule")
    assert not (await service._dispatch_operation(row["id"]))[0]
    assert not (await service.publish(text="Private", idempotency_key="duplicate"))[0]
    rows = audit.query_x_audit(action="policy_hold")
    assert [r["policy_code"] for r in rows] == ["reservation", "missed_time", "review_changed", "post_policy"]
    assert all(r["error_detail"] == REASONS[r["policy_code"]] for r in rows)
    assert "Private" not in str(rows) and not state["calls"]


async def test_insights_read_only_ledger_ids_and_check_each_author_and_current_account(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_ui.x_api import protected_router

    service, _, _, _, state = env
    app = FastAPI()
    app.include_router(protected_router)
    calls = []
    scenario = "partial"

    async def request(self, method, path, **kwargs):
        calls.append((method, path))
        if scenario == "changed":
            state["cfg"] = replace(state["cfg"], account_id="987")
        if scenario == "denied":
            raise XApiError("private", status=403)
        rows = [{"id": "901", "author_id": "123", "public_metrics": {
                    "like_count": 0, "reply_count": True, "impression_count": -1, "quote_count": 2, "unknown": 5}},
                {"id": "902", "author_id": "456", "public_metrics": {"like_count": 99}},
                {"id": "999", "author_id": "123", "public_metrics": {"like_count": 45}}]
        if scenario == "duplicate":
            rows.append(rows[0])
        return {"data": rows}

    monkeypatch.setattr(XClient, "_request", request)
    with TestClient(app) as client:
        def read(**changes):
            return client.post("/api/x/post-metrics", headers={"X-Requested-With": "XMLHttpRequest"},
                               json={"expected_account_id": "123", **changes})

        assert read().json()["requested"] == 0
        assert read(ids=["999"]).status_code == 422
        assert read(expected_account_id="987").status_code == 409
        assert (await service.publish(text="First"))[0] and (await service.publish(text="Second"))[0]
        assert not calls
        data = read().json()
        assert data["requested"] == 2 and data["account"] == "123"
        assert data["rows"] == [{"id": "901", "counts": {"like_count": 0, "quote_count": 2}}]
        assert calls == [("GET", "/2/tweets?ids=902,901&tweet.fields=public_metrics,author_id")]
        scenario = "duplicate"
        assert read().json()["rows"] == []
        scenario = "denied"
        assert read().json() == {"ok": False, "code": "denied"}
        scenario = "changed"
        assert read().json() == {"ok": False, "code": "account_changed"}


async def test_concurrent_same_intent_sends_once(env):
    service, store, posts, _, state = env
    outcomes = await asyncio.gather(*(service.publish(text="One intent", idempotency_key="same") for _ in range(2)))
    assert len(state["calls"]) == 1
    assert len({result["operation_id"] for _, result in outcomes}) == 1
    assert (await service.publish(text="One intent", idempotency_key="same"))[1]["replayed"]
    assert posts.count_since(0) == 1


@pytest.mark.parametrize("change", ["none", "account", "credentials", "signer", "revoked"])
async def test_recheck_the_bound_account_after_authentication(env, monkeypatch, change):
    import httpx
    from kazma_core.x_api.client import XClient
    from kazma_core.x_api.config import XCredentials

    service, store, _, _, state = env
    replacement = XCredentials("other", "s", "t", "ts")
    client = XClient(replacement if change == "signer" else state["cfg"].credentials)

    async def authenticate(*args):
        if change == "account":
            state["cfg"] = replace(state["cfg"], account_id="999")
        elif change == "credentials":
            state["cfg"] = replace(state["cfg"], credentials=replacement)
        elif change == "revoked":
            state["cfg"] = replace(state["cfg"], enabled=False)
        return {}

    async def receive(request):
        state["calls"].append(request.method)
        return httpx.Response(201, json={"data": {"id": "901"}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(receive)))
    monkeypatch.setattr(client, "_auth_headers", authenticate)
    monkeypatch.setattr(service, "_client", lambda cfg: client)
    ok, result = await service.publish(text="Bound to the reviewed account")
    row = store.get(result["operation_id"], tenant_id="default")
    if change == "none":
        assert ok and row["state"] == "published" and state["calls"] == ["POST"]
    else:
        assert not ok and result["outcome"] == "not_sent" and not state["calls"]
        assert "[x.identity_changed]" in row["reason"]


async def test_emergency_after_claim_blocks_send(env, monkeypatch):
    from kazma_core.x_api import governance as gov

    service, store, _, _, state = env
    claim = store.claim
    policy = [gov.Policy()]
    monkeypatch.setattr(gov, "load_policy", lambda: policy[0])

    def pause(*args, **kwargs):
        row = claim(*args, **kwargs)
        policy[0] = gov.Policy(pause_all=True)
        return row

    monkeypatch.setattr(store, "claim", pause)
    ok, result = await service.publish(text="Hold this send")
    assert not ok and result["outcome"] == "not_sent" and "paused" in result["error"]
    assert not state["calls"]


async def test_transport_hold_cannot_be_retried_as_a_network_outage(env):
    from kazma_core.x_api import governance as gov
    from kazma_core.x_api.client import XWriteHeld

    service, store, _, _, state = env
    row = service._reserve(state["cfg"], text="Paused in transport", reply_to_id="", due_at=time.time(),
                           idempotency_key="transport-hold", origin="schedule")
    state["error"] = XWriteHeld("Paused in transport")
    ok, result = await service._dispatch_operation(row["id"])
    assert not ok and result["state"] == "awaiting_approval"
    held = store.get(row["id"], tenant_id="default")
    assert held["updated_at"] > row["created_at"]
    assert gov.action_for(held).reviewed_at == row["created_at"]
    assert store.events(row["id"], tenant_id="default")[-1]["state"] == "awaiting_approval"
    state["error"] = None
    assert not (await service._dispatch_operation(row["id"]))[0]
    assert len(state["calls"]) == 1


async def test_resume_does_not_catch_up_a_booking_created_before_the_pause(env, monkeypatch):
    from kazma_core.x_api import governance as gov

    service, store, _, _, state = env
    row = service._reserve(state["cfg"], text="Review this booking", reply_to_id="", due_at=time.time(),
                           idempotency_key="test-resume", origin="schedule")
    policy = gov.Policy(review_before=time.time())
    monkeypatch.setattr(gov, "load_policy", lambda: policy)
    ok, result = await service._dispatch_operation(row["id"])
    assert not ok and result["state"] == "awaiting_approval"
    assert not state["calls"]
    held = store.get(row["id"], tenant_id="default")
    assert service.update_schedule(row["id"], expected_version=held["version"],
                                   action="reschedule", due_at=time.time() + 600)
    reviewed = store.get(row["id"], tenant_id="default")
    assert reviewed["state"] == "scheduled"
    assert not gov.hold_reason(gov.action_for(reviewed))


@pytest.mark.parametrize("changed", [
    {"metadata": {"quote_tweet_id": "22", "media_ids": ["3", "4"]}},
    {"metadata": {"quote_tweet_id": "11", "media_ids": ["4", "3"]}},
    {"metadata": {}}, {"origin": "immediate"},
])
def test_a_booking_cannot_be_replayed_as_another_action_or_attachment_set(env, changed):
    from kazma_core.x_api.publication_store import PublicationConflictError

    _, store, _, _, _ = env
    booking = dict(tenant_id="default", account_id="123", credential_revision="keys", idempotency_key="intent",
                   text="Reviewed", reply_to_id="", due_at=time.time() + 600, max_day=5, max_month=10,
                   duplicate_days=30, origin="schedule", metadata={"quote_tweet_id": "11", "media_ids": ["3", "4"]})
    original = store.reserve(**booking)
    assert store.reserve(**booking)["id"] == original["id"]
    with pytest.raises(PublicationConflictError):
        store.reserve(**{**booking, **changed})


async def test_a_reviewed_private_booking_does_not_dispatch_after_public_verification(env):
    service, store, _, _, state = env
    state["cfg"] = replace(state["cfg"], audience="protected")
    row = service._reserve(state["cfg"], text="Followers only", reply_to_id="", due_at=time.time(),
                           idempotency_key="audience", origin="schedule", metadata={"expected_audience": "protected"})
    state["cfg"] = replace(state["cfg"], audience="public")
    ok, result = await service._dispatch_operation(row["id"])
    assert not ok and result["state"] == "awaiting_approval"
    assert "audience" in result["error"] and state["calls"] == []
    with pytest.raises(ValueError, match="audience"):
        service.update_schedule(row["id"], expected_version=result["version"],
                                action="reschedule", due_at=time.time() + 3600)
    assert store.get(row["id"], tenant_id="default")["state"] == "awaiting_approval"


async def test_a_file_change_after_review_holds_the_booking_without_sending(env, tmp_path, monkeypatch):
    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.x_api import references, stance

    service, store, _, _, state = env
    path = tmp_path / "harbor.txt"
    path.write_text("يغلق الميناء عند الثامنة", encoding="utf-8")
    cfg = replace(stance.get_reply_config(), drafting_references=(str(path),))
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    artifacts = ArtifactStore(tmp_path / "drafts.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: artifacts)
    source = references.load_references(cfg.drafting_references)[0]
    draft = artifacts.save_proposal("default", "", "x_posts", ["Harbor closes at eight."],
                                    reviews=[{"references": [source.summary()]}])["items"][0]
    row = service._reserve(state["cfg"], text=draft["text"], reply_to_id="", due_at=time.time(),
                           idempotency_key="harbor", origin="schedule", metadata={"proposal_id": draft["id"]})
    assert str(path.name) not in row["metadata"]
    path.write_text("يغلق الميناء عند التاسعة", encoding="utf-8")
    ok, result = await service._dispatch_operation(row["id"])
    assert not ok and result["state"] == "awaiting_approval" and not state["calls"]
    assert "references changed" in result["error"]
    with pytest.raises(ValueError, match="references changed"):
        service.update_schedule(row["id"], expected_version=result["version"], action="reschedule",
                                due_at=time.time() + 1200)
    assert store.get(row["id"], tenant_id="default")["state"] == "awaiting_approval"


async def test_unknown_response_is_not_resubmitted(env):
    from kazma_core.x_api.client import XApiError

    service, _, _, _, state = env
    state["error"] = XApiError("Response lost", outcome="unknown")
    ok, first = await service.publish(text="Possible post", idempotency_key="unknown")
    assert not ok and first["posted"] is None and first["state"] == "outcome_unknown"
    await service.publish(text="Possible post", idempotency_key="unknown")
    assert not (await service.publish(text="Possible post", idempotency_key="different"))[0]
    assert len(state["calls"]) == 1


async def test_projection_failure_preserves_known_result_and_replays_without_send(env, monkeypatch):
    service, store, posts, _, state = env
    record = posts.record
    monkeypatch.setattr(posts, "record", lambda **kwargs: (_ for _ in ()).throw(OSError("disk refused")))
    ok, result = await service.publish(text="Known success", idempotency_key="receipt")
    assert ok and result["posted"] is True and result["repair_needed"]
    assert store.get(result["operation_id"], tenant_id="default")["state"] == "published"
    monkeypatch.setattr(posts, "record", record)
    await asyncio.to_thread(service._project_pending)
    assert posts.count_since(0) == 1
    assert store.outbox(tenant_id="default") == []
    await service.publish(text="Known success", idempotency_key="receipt")
    assert len(state["calls"]) == 1


async def test_scheduled_and_immediate_posts_share_final_cap(env):
    service, _, _, _, state = env
    state["cfg"] = replace(state["cfg"], max_posts_per_day=1)
    ok, _ = await asyncio.to_thread(service.schedule, text="Reserved", fire_at=time.time() + 60)
    assert ok
    ok, result = await service.publish(text="Immediate", idempotency_key="cap")
    assert not ok and "cap" in result["error"] and state["calls"] == []


async def test_future_reservations_do_not_consume_todays_capacity(env):
    service, _, _, _, state = env
    state["cfg"] = replace(state["cfg"], max_posts_per_day=1)
    assert (await asyncio.to_thread(service.schedule, text="Later", fire_at=time.time() + 86410))[0]
    assert (await service.publish(text="Now", idempotency_key="now"))[0]


async def test_account_change_holds_approved_schedule(env):
    service, store, _, scheduled, state = env
    ok, result = await asyncio.to_thread(service.schedule, text="Bound account", fire_at=time.time() + 60)
    assert ok
    with store._connection() as conn:
        conn.execute("UPDATE x_operations SET due_at = ? WHERE id = ?", (time.time() - 1, result["operation_id"]))
    state["cfg"] = replace(state["cfg"], account_id="456")
    await service.fire_due_operations()
    row = store.get(result["operation_id"], tenant_id="default")
    assert row["state"] == "awaiting_approval" and state["calls"] == []
    assert scheduled.get(result["id"]).status == "held"


async def test_a_text_post_does_not_read_media_capability(env, monkeypatch):
    service, _, _, _, state = env

    def boom(_meta):
        raise AssertionError("a text post checked media")

    monkeypatch.setattr(service, "_media_hold", boom)
    ok, result = await service.publish(text="Plain words", idempotency_key="plain")
    assert ok and result["posted"] is True and state["calls"]

    def hold(meta):
        state["held"] = list(meta.get("media_ids") or [])
        return "Media stays off until a capability check allows it."

    monkeypatch.setattr(service, "_media_hold", hold)
    ok, result = await service.publish(
        text="A photo", idempotency_key="photo", metadata={"media_ids": ["m1"]},
    )
    assert not ok and result["outcome"] == "not_sent"
    assert state["held"] == ["m1"]
    assert "Media stays off" in result["error"]
    assert len(state["calls"]) == 1


async def test_cancellation_during_network_stays_unknown(env):
    service, store, _, _, state = env
    state["entered"] = asyncio.Event()
    state["wait"] = asyncio.Event()
    task = asyncio.create_task(service.publish(text="Interrupted", idempotency_key="cancel"))
    await asyncio.wait_for(state["entered"].wait(), timeout=10)
    assert state["calls"]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    rows = store.list_operations(tenant_id="default")
    assert rows[0]["state"] == "outcome_unknown"
    await service.publish(text="Interrupted", idempotency_key="cancel")
    assert len(state["calls"]) == 1


def test_old_projection_cannot_overwrite_cancelled_state(env):
    service, store, _, scheduled, _ = env
    _, result = service.schedule(text="Cancelled", fire_at=time.time() + 60)
    old = store.get(result["operation_id"], tenant_id="default")
    assert service.cancel_schedule(result["id"])
    scheduled.project_operation(old)
    assert scheduled.get(result["id"]).status == "cancelled"


def test_stale_outbox_ack_does_not_hide_new_transition(env):
    service, store, _, _, _ = env
    _, result = service.schedule(text="Repair race", fire_at=time.time() + 60)
    row = store.get(result["operation_id"], tenant_id="default")
    store.reschedule(row["id"], tenant_id="default", expected_version=row["version"],
                     due_at=time.time() + 120, max_day=2, max_month=10)
    entry = store.outbox(tenant_id="default")[0]
    assert not store.finish_projection(entry["id"], tenant_id="default", expected_version=row["version"])
    assert store.outbox(tenant_id="default")


def test_a_booked_repost_returns_the_cancel_id(env):
    service, store, _, scheduled, _ = env
    ok, result = service.schedule_repost(tweet_id="1999000000000000001", fire_at=time.time() + 120)
    assert ok and isinstance(result["id"], int)
    assert scheduled.get(result["id"]).operation_id == result["operation_id"]
    assert service.cancel_schedule(result["id"])
    assert store.get(result["operation_id"], tenant_id="default")["state"] == "cancelled"


async def test_a_due_repost_asks_its_switch_and_the_live_cap(env, monkeypatch):
    service, store, _, _, state = env
    state["cfg"] = replace(state["cfg"], max_posts_per_day=1000, max_posts_per_month=1000)
    tools: list[str] = []
    real = service._work_scope

    async def watch(tenant, booker="", *, tool=""):
        tools.append(tool)
        return await real(tenant, booker, tool=tool)

    class Client:
        async def repost_post(self, user_id, tweet_id):
            state.setdefault("reposts", []).append(tweet_id)
            return tweet_id

        async def create_tweet(self, text, *, reply_to_id="", **_extra):
            state.setdefault("posts", []).append(text)
            return {"id": "9001"}

    monkeypatch.setattr(service, "_work_scope", watch)
    monkeypatch.setattr(service, "_client", lambda cfg: Client())
    ok, post = service.schedule(text="A booked post", fire_at=time.time() + 90)
    ok_repost, repost = service.schedule_repost(
        tweet_id="1999000000000000002", fire_at=time.time() + 90)
    assert ok and ok_repost
    with store._connection() as conn:
        conn.execute("UPDATE x_operations SET due_at = ? WHERE id IN (?, ?)",
                     (time.time() - 1, post["operation_id"], repost["operation_id"]))
    await service.fire_due_operations()
    assert "x_schedule_post" in tools
    assert "x_schedule_repost" in tools
    assert state["reposts"] == ["1999000000000000002"]
    # Booked while the cap still allows it. Lowering the cap after that
    # stops the fire.
    ok_held, held = service.schedule_repost(
        tweet_id="1999000000000000003", fire_at=time.time() + 90)
    assert ok_held, held
    state["cfg"] = replace(state["cfg"], max_posts_per_day=0, max_posts_per_month=0)
    state["reposts"] = []
    with store._connection() as conn:
        conn.execute("UPDATE x_operations SET due_at = ? WHERE id = ?",
                     (time.time() - 1, held["operation_id"]))
    await service.fire_due_operations()
    row = store.get(held["operation_id"], tenant_id="default")
    assert row["state"] == "awaiting_approval"
    assert "1999000000000000003" not in state["reposts"]


async def test_unbound_legacy_booking_is_held_not_redirected(env):
    service, store, _, scheduled, state = env
    ident = scheduled.add(text="Old booking", fire_at=time.time() - 60)
    await service.fire_due_operations()
    post = scheduled.get(ident)
    assert post.status == "held" and post.operation_id and state["calls"] == []
    rows = store.list_operations(tenant_id="default")
    assert len(rows) == 1 and rows[0]["state"] == "awaiting_approval"
    await service.fire_due_operations()
    assert len(store.list_operations(tenant_id="default")) == 1


async def test_unmanaged_old_send_stays_unknown_after_migration(env):
    service, store, _, scheduled, state = env
    ident = scheduled.add(text="Old send", fire_at=time.time() - 60)
    scheduled.claim_send(ident, tenant_id="default")
    await service.fire_due_operations()
    assert scheduled.get(ident).status == "outcome_unknown"
    assert store.list_operations(tenant_id="default")[0]["state"] == "outcome_unknown"
    assert state["calls"] == []


async def test_fenced_legacy_commitments_count_before_new_booking(env):
    service, store, _, scheduled, state = env
    state["cfg"] = replace(state["cfg"], max_posts_per_day=1)
    scheduled.add(text="Existing reservation", fire_at=time.time() + 60)
    ok, result = await asyncio.to_thread(service.schedule, text="New reservation", fire_at=time.time() + 120)
    assert not ok and "cap" in result["error"]
    assert len(store.list_operations(tenant_id="default")) == 1
    assert state["calls"] == []


async def test_a_caller_cannot_turn_auto_into_reviewed_by_naming_an_approver(env, tmp_path, monkeypatch):
    from kazma_core.x_api import reply_store, stance
    from kazma_core.x_api.approval import capture_basis

    service, _, _, _, state = env
    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    assert replies.claim(summon_id="98", parent_id="98", target_handle="author", summoner="guest")
    replies.mark_sending("98", draft="Automatic", subject_id="test",
                         decision={"approval_basis": capture_basis(stance.get_reply_config())})
    ok, result = await service.publish(text="Automatic", reply_to_id="98", origin="reply",
                                       metadata={"summon_id": "98", "approval_actor": "claimed"})
    assert not ok and "direct request" in result["error"] and not state["calls"]


async def test_reply_service_binds_stored_draft_and_atomic_limits(env, tmp_path, monkeypatch):
    from kazma_core.x_api import reply_store, stance

    service, _, _, _, state = env
    replies = reply_store.XReplyStore(tmp_path / "replies.db")
    cfg = replace(stance.get_reply_config(), max_replies_per_day=5,
                  max_replies_per_target_per_day=1, cooldown_per_thread_s=0, summoners=())
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    monkeypatch.setattr(reply_store, "get_reply_store", lambda: replies)
    for sid, text in (("first", "First reply"), ("second", "Second reply")):
        from kazma_core.x_api.approval import capture_basis
        from kazma_core.x_api.consent import mention_facts
        replies.claim(summon_id=sid, parent_id=sid, target_handle="same", summoner="stranger",
                      recipient=mention_facts({"author_id": "22"}, account_id="123", handle="kazma"))
        replies.mark_awaiting(sid, draft=text, subject_id="card", decision={"approval_basis": capture_basis(cfg)})
        assert replies.claim_approval(sid, expected_updated_at=replies.get(sid).updated_at, expected_revision=replies.get(sid).revision)
    outcomes = await asyncio.gather(*(service.publish(text=text, reply_to_id=sid, idempotency_key=sid,
                                      origin="reply", metadata={"summon_id": sid})
                                     for sid, text in (("first", "First reply"), ("second", "Second reply"))))
    assert sum(ok for ok, _ in outcomes) == 1
    assert len(state["calls"]) == 1


async def test_confirm_db_failure_repairs_from_correlated_receipt_without_resend(env, tmp_path, monkeypatch):
    from kazma_core.x_api import audit
    from kazma_core.x_api.operation_context import current_operation_id

    service, store, _, _, state = env
    receipts = audit.XAuditLog(tmp_path / "audit.db")
    monkeypatch.setattr(audit, "get_x_audit", lambda: receipts)
    class Client:
        async def create_tweet(self, text, *, reply_to_id=""):
            state["calls"].append(text)
            receipts.log(action="post", method="POST", endpoint="/2/tweets", http_status=201,
                         operation_id=current_operation_id(), request_body={"text": text}, response_body={"data": {"id": "901"}})
            return {"id": "901"}
    monkeypatch.setattr(service, "_client", lambda cfg: Client())
    confirm = store.confirm
    monkeypatch.setattr(store, "confirm", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("write refused")))
    ok, result = await service.publish(text="Remote confirmed", idempotency_key="audit-repair")
    assert ok and result["repair_needed"]
    assert store.get(result["operation_id"], tenant_id="default")["state"] == "sending"
    monkeypatch.setattr(store, "confirm", confirm)
    assert await asyncio.to_thread(service._reconcile_receipts) == 1
    assert store.get(result["operation_id"], tenant_id="default")["state"] == "published"
    await service.publish(text="Remote confirmed", idempotency_key="audit-repair")
    assert len(state["calls"]) == 1


async def test_similar_text_or_wrong_payload_audit_does_not_prove_unknown_send(env, tmp_path, monkeypatch):
    from kazma_core.x_api import audit
    from kazma_core.x_api.client import XApiError

    service, store, _, _, state = env
    receipts = audit.XAuditLog(tmp_path / "audit.db")
    monkeypatch.setattr(audit, "get_x_audit", lambda: receipts)
    state["error"] = XApiError("lost", outcome="unknown")
    _, result = await service.publish(text="Original", idempotency_key="unconfirmed")
    for operation_id, text in (("", "Original"), (result["operation_id"], "Wrong payload")):
        receipts.log(action="post", method="POST", endpoint="/2/tweets", http_status=201,
                     operation_id=operation_id, request_body={"text": text}, response_body={"data": {"id": "901"}})
    assert await asyncio.to_thread(service._reconcile_receipts) == 0
    assert store.get(result["operation_id"], tenant_id="default")["state"] == "outcome_unknown"
