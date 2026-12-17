"""Bilingual recipient consent and opt-out regressions."""

from __future__ import annotations

import pytest

from kazma_core.x_api.consent import _asks_for_reply, mention_facts, opts_out, _recipient_key


@pytest.mark.parametrize("text", [
    "@kazma STOP", "Please unsubscribe", "Please don't reply to me", "No more replies!",
    "@kazma تَوَقَّف", "إلـغاء الاشتراك", "لا ترد علي", "ما أبي ردود", "لا تراسلني",
])
def test_opt_out_precedes_linguistic_routing(text):
    assert opts_out(text)
    assert not _asks_for_reply(text, "kazma")


@pytest.mark.parametrize("text", ["@Kazma could you help me?", "@kazma اشرح لي التسجيل", "@kazma ساعدني"])
def test_explicit_request_in_original_mention(text):
    assert not opts_out(text)
    assert _asks_for_reply(text, "kazma")
    assert not _asks_for_reply(text, "other")
    assert not _asks_for_reply(text + " @other", "kazma")
    assert not _asks_for_reply(text + " لا ترد", "kazma")


@pytest.mark.parametrize("text", ["@kazma", "CC @kazma", "cc @kazma please explain", "@kazma خبر جميل", "@kazma 🙂"])
def test_tagging_alone_never_grants_permission(text):
    assert not _asks_for_reply(text, "kazma")


@pytest.mark.parametrize("text", ["@kazma how stop notifications?", "@kazma كيف أوقف التنبيهات؟", "طريقة إلغاء الطلب"])
def test_informational_questions_do_not_permanently_suppress_a_recipient(text):
    assert not opts_out(text)


def test_permission_follows_ids_and_is_scoped_to_the_posting_account():
    tweet = {"text": "@kazma please help", "author_id": "222"}
    facts = mention_facts(tweet, account_id="111", handle="kazma")
    assert facts["requested"] and facts["recipient"] == _recipient_key("111", "222")
    assert facts["recipient"] != _recipient_key("333", "222")
    assert not mention_facts({"text": tweet["text"]}, account_id="111", handle="kazma")["requested"]


def test_dispatch_rechecks_activation_all_subjects_and_expiring_qualification(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from kazma_core.x_api import consent, governance, qualification, stance
    from kazma_core.x_api.verification import CHECK_NAMES

    account = SimpleNamespace(account_id="101", handle="ouraccount", verified_username="ouraccount")
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: account)
    monkeypatch.setattr(governance, "load_policy", lambda: governance.Policy(
        permission_account=account.account_id, disclosure_confirmed=True, permission_at=1))
    monkeypatch.setattr(stance, "_killed", lambda: False)
    card = stance.Subject(id="a", match=("coffee",), allow_auto=True)
    cfg = replace(stance.get_reply_config(), enabled=True, mode="auto", stance_check=True,
                  subjects=(card, replace(card, id="b", allow_auto=False)))
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    monkeypatch.setattr(qualification, "qualification_hold", lambda cfg: "")
    mention = {"author_id": "201", "text": "@ouraccount ساعدني"}
    facts = mention_facts(mention, account_id=account.account_id, handle=account.handle)
    decision = {"summon_context": {"recipient_facts": facts}, "subject_ids": ["a"],
                "checks": [{"check": name, "verdict": "pass"} for name in CHECK_NAMES]}
    record = SimpleNamespace(decision=decision, summon_text=mention["text"])
    assert not consent.dispatch_hold(record, automatic=True)
    cfg = replace(cfg, job="research", job_limit="draft", job_revision=1)
    assert consent.dispatch_hold(record, automatic=True) == governance.REASONS["job_draft"]
    assert not consent.dispatch_hold(record, automatic=False)
    cfg = replace(cfg, job_limit="qualified")
    for verified in ("", "renamed"):
        account.verified_username = verified
        assert consent.dispatch_hold(record, automatic=True)
    account.verified_username = "ouraccount"
    decision["subject_ids"].append("b")
    assert consent.dispatch_hold(record, automatic=True)
    decision["subject_ids"].pop()
    decision["checks"][0]["verdict"] = "unknown"
    assert consent.dispatch_hold(record, automatic=True)
    decision["checks"][0]["verdict"] = "pass"
    monkeypatch.setattr(qualification, "qualification_hold", lambda cfg: "evaluation expired")
    assert consent.dispatch_hold(record, automatic=True) == "evaluation expired"
    cfg = replace(cfg, mode="draft")
    assert "disabled" in consent.dispatch_hold(record, automatic=True)
    assert not consent.dispatch_hold(record, automatic=False)


def test_job_limits_require_separate_activation_current_account_and_revision(monkeypatch):
    from dataclasses import replace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import RUNTIME, classify
    from kazma_core.settings_scope import SPACE, _scope_of_key
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api import config, jobs, qualification, stance
    from kazma_ui.x_reply_api import protected_router, router

    async def no_loop():
        pass

    monkeypatch.setattr("kazma_core.x_api.mentions_fire.ensure_mentions_loop", no_loop)
    account = replace(config.get_x_config(), account_id="123")
    monkeypatch.setattr(config, "get_x_config", lambda: account)
    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    assert is_protected_config_key(jobs.JOBS_KEY)
    assert classify(jobs.JOBS_KEY) == RUNTIME
    assert _scope_of_key(jobs.JOBS_KEY) == SPACE
    headers = {"X-Requested-With": "XMLHttpRequest"}
    limits = jobs.presentation("123")["limits"]
    assert len(limits) == 7 and set(limits.values()) == {"draft"}
    review = {"active": "brand", "limits": {**limits, "support": "qualified"}, "account": "123", "approved": True}
    with TestClient(app) as client:
        def save(revision, change, mode="draft"):
            return client.put("/api/x/reply", headers=headers,
                              json={"expected_revision": revision, "mode": mode, "job_review": change})

        assert save(0, {**review, "approved": False}).status_code == 422
        assert save(0, {**review, "account": "999"}).status_code == 409
        assert save(None, review).status_code == 409
        assert save(0, {**review, "limits": {"official": "draft"}}).status_code == 422
        assert save(0, review, "auto").status_code == 409
        assert save(0, review).status_code == 200
        assert save(0, review).status_code == 409
        original = stance.get_reply_config()
        assert qualification.qualification_hold_code(original) == "job_draft"
        assert qualification.qualification_status()["reason"] == qualification.HOLD_TEXT["job_draft"]
        assert jobs.current() == ("brand", "draft", 1)
        assert save(1, {**review, "active": "support"}).status_code == 200
        assert jobs.current() == ("support", "qualified", 2)
        assert jobs.presentation("123")["limits"]["brand"] == "draft"
        updated = stance.get_reply_config()
        assert qualification.pipeline_fingerprint(updated) != qualification.pipeline_fingerprint(original)
        assert qualification.qualification_hold_code(updated) == "evaluation_missing"
        assert updated.mode != "auto"
        with tenant_scope("other"):
            assert not jobs.presentation("123")["active"]
        account = replace(account, account_id="999")
        assert jobs.current() == ("", "draft", 2)
        assert jobs.presentation("999")["limits"] == limits
        monkeypatch.setattr(jobs, "_saved", lambda: (_ for _ in ()).throw(OSError("unavailable")))
        assert stance.get_reply_config().job_limit == "draft"


def test_restore_preserves_newer_opt_outs_without_importing_later_conversations(tmp_path, monkeypatch):
    from kazma_core import paths
    from kazma_core.backup.newer_kept import keep_newer
    from kazma_core.backup.restore import _keep_newer_copies
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.reply_store import XReplyStore

    here, incoming = tmp_path / "current", tmp_path / "staged"
    monkeypatch.setattr(paths, "data_dir", lambda **_: here)
    name = "x_replies.db"
    current = XReplyStore(here / name)
    with tenant_scope("one"):
        current.suppress("a" * 64)
        assert current.claim(summon_id="123", parent_id="456", summoner="human", target_handle="target")
    # A backup that predates X has no incoming file.
    assert _keep_newer_copies(incoming)[1]
    restored = XReplyStore(incoming / name)
    with tenant_scope("one"):
        assert restored.is_suppressed("a" * 64)
        assert not restored.get("123", include_archived=True)
    with tenant_scope("two"):
        assert not restored.is_suppressed("a" * 64)
        restored.suppress("b" * 64)
        current.suppress("c" * 64)
        assert keep_newer(name, incoming / name, here / name) == 1
        assert keep_newer(name, incoming / name, here / name) == 0
        assert restored.is_suppressed("b" * 64) and restored.is_suppressed("c" * 64)
        assert not current.is_suppressed("b" * 64)


def test_account_attestation_does_not_override_recipient_intent_or_withdrawal(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api import governance as gov
    from kazma_core.x_api.consent import reply_hold
    from kazma_core.x_api.reply_store import XReplyStore

    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: SimpleNamespace(account_id="10"))
    db = tmp_path / "replies.db"
    store = XReplyStore(db)
    monkeypatch.setattr("kazma_core.x_api.reply_store.get_reply_store", lambda: store)
    facts = mention_facts({"author_id": "22", "text": "@agent please answer"}, account_id="10", handle="agent")
    with tenant_scope("consent"):
        assert reply_hold(facts, automatic=True)
        with pytest.raises(gov.PolicyConflict):
            gov.save_policy(gov.Controls(), expected_revision=0, permission_account="11", disclosure_confirmed=True)
        with pytest.raises(gov.PolicyConflict):
            gov.save_policy(gov.Controls(), expected_revision=0, permission_account="10")
        gov.save_policy(gov.Controls(), expected_revision=0, permission_account="10", disclosure_confirmed=True)
        assert not reply_hold(facts, automatic=True)
        assert reply_hold({**facts, "requested": False}, automatic=True)
        assert reply_hold({**facts, "account_id": "11"}, automatic=True)
        store.suppress(facts["recipient"])
        store = XReplyStore(db)
        assert reply_hold(facts, automatic=True)
        assert reply_hold(facts, automatic=False)
        assert not store.is_suppressed(_recipient_key("11", "22"))
    with tenant_scope("elsewhere"):
        assert not store.is_suppressed(facts["recipient"])
        assert reply_hold(facts, automatic=True)
