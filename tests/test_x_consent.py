"""Bilingual recipient consent and opt-out regressions."""

from __future__ import annotations

import pytest

from kazma_core.x_api.consent import asks_for_reply, mention_facts, opts_out, recipient_key


@pytest.mark.parametrize("text", [
    "@kazma STOP", "Please unsubscribe", "Please don't reply to me", "No more replies!",
    "@kazma تَوَقَّف", "إلـغاء الاشتراك", "لا ترد علي", "ما أبي ردود", "لا تراسلني",
])
def test_opt_out_precedes_linguistic_routing(text):
    assert opts_out(text)
    assert not asks_for_reply(text, "kazma")


@pytest.mark.parametrize("text", ["@Kazma could you help me?", "@kazma اشرح لي التسجيل", "@kazma ساعدني"])
def test_explicit_request_in_original_mention(text):
    assert not opts_out(text)
    assert asks_for_reply(text, "kazma")
    assert not asks_for_reply(text, "other")
    assert not asks_for_reply(text + " @other", "kazma")
    assert not asks_for_reply(text + " لا ترد", "kazma")


@pytest.mark.parametrize("text", ["@kazma", "CC @kazma", "cc @kazma please explain", "@kazma خبر جميل", "@kazma 🙂"])
def test_tagging_alone_never_grants_permission(text):
    assert not asks_for_reply(text, "kazma")


@pytest.mark.parametrize("text", ["@kazma how stop notifications?", "@kazma كيف أوقف التنبيهات؟", "طريقة إلغاء الطلب"])
def test_informational_questions_do_not_permanently_suppress_a_recipient(text):
    assert not opts_out(text)


def test_permission_follows_ids_and_is_scoped_to_the_posting_account():
    tweet = {"text": "@kazma please help", "author_id": "222"}
    facts = mention_facts(tweet, account_id="111", handle="kazma")
    assert facts["requested"] and facts["recipient"] == recipient_key("111", "222")
    assert facts["recipient"] != recipient_key("333", "222")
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
        assert not store.is_suppressed(recipient_key("11", "22"))
    with tenant_scope("elsewhere"):
        assert not store.is_suppressed(facts["recipient"])
        assert reply_hold(facts, automatic=True)
