"""Publishing controls hold every write path without suppressing reads."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from kazma_core.x_api import governance as gov


def _at(hour: int) -> float:
    return datetime(2030, 1, 1, hour, tzinfo=timezone.utc).timestamp()


@pytest.mark.parametrize("level,expected", [("normal", ""), ("watch", "pause_auto"), ("crisis", "crisis")])
def test_scoped_pauses_and_precedence(level, expected):
    auto = gov.Action(automatic_reply=True)
    manual = gov.Action()
    scheduled = gov.Action(scheduled=True)
    assert gov.decide(gov.Policy(level=level), auto, now=_at(1)) == expected
    assert gov.decide(gov.Policy(level=level, pause_all=True), auto, now=_at(1)) == "pause_all"
    for action in (manual, scheduled):
        assert not gov.decide(gov.Policy(pause_auto=True), action, now=_at(1))
    assert gov.decide(gov.Policy(pause_schedule=True), scheduled, now=_at(1)) == "pause_schedule"
    assert not gov.decide(gov.Policy(pause_schedule=True), auto, now=_at(1))


def test_one_paused_subject_holds_a_combined_answer_and_leaves_unrelated_work_alone():
    controls = gov.Policy(paused_subjects=["coffee"])
    assert gov.decide(controls, gov.Action(automatic_reply=True, subjects=("tea", "coffee")), now=_at(1)) == "pause_subject"
    assert not gov.decide(controls, gov.Action(automatic_reply=True, subjects=("tea",)), now=_at(1))
    assert not gov.decide(controls, gov.Action(subjects=("coffee",)), now=_at(1))
    with pytest.raises(ValueError):
        gov.Controls(paused_subjects=["coffee", "coffee"])


def test_statement_recalls_only_a_verified_draft_and_never_lifts_crisis(monkeypatch):
    from types import SimpleNamespace

    from kazma_core.tenant_context import tenant_scope

    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: SimpleNamespace(account_id="32"))
    with tenant_scope("crisis"):
        for text, account in (("A statement", "33"), ("س" * 281, "32")):
            with pytest.raises(gov.PolicyConflict):
                gov.save_policy(gov.Controls(statement=text, statement_account=account), expected_revision=0)
        policy = gov.save_policy(gov.Controls(statement="نراجع الأمر.", statement_account="32", level="crisis"),
                                 expected_revision=0)
        assert gov.load_policy().statement == policy.statement
        assert gov.decide(policy, gov.Action(), now=_at(1)) == "crisis"
    with tenant_scope("other"):
        assert not gov.load_policy().statement


def test_civil_windows_cross_midnight_and_hold_late_posts():
    policy = gov.Policy(quiet_start="22:00", quiet_end="05:00", zone="Asia/Kuwait",
                        blackout_start=int(_at(9)), blackout_end=int(_at(11)))
    for hour, code in [(18, ""), (19, "quiet_hours"), (1, "quiet_hours"), (2, ""), (9, "blackout"), (11, "")]:
        assert gov.decide(policy, gov.Action(automatic_reply=True), now=_at(hour)) == code
        assert not gov.decide(policy, gov.Action(), now=_at(hour))
    assert gov.decide(policy, gov.Action(scheduled=True, due_at=_at(1)), now=_at(2)) == "quiet_hours"
    assert not gov.decide(policy, gov.Action(scheduled=True, due_at=_at(12), booking=True), now=_at(9))


def test_controls_are_space_bound_and_resume_cannot_release_old_bookings():
    from kazma_core.tenant_context import tenant_scope

    with tenant_scope("studio-one"):
        first = gov.save_policy(gov.Controls(pause_schedule=True), expected_revision=0)
        with pytest.raises(gov.PolicyConflict):
            gov.save_policy(gov.Controls(), expected_revision=0)
        assert gov.load_policy() == first
    with tenant_scope("studio-two"):
        assert gov.load_policy() == gov.Policy()
    with tenant_scope("studio-one"):
        resumed = gov.save_policy(gov.Controls(), expected_revision=first.revision)
        assert resumed.review_before > 0
        assert gov.hold_reason(gov.Action(scheduled=True, reviewed_at=resumed.review_before))
        assert not gov.hold_reason(gov.Action(scheduled=True, reviewed_at=resumed.review_before + 1))


@pytest.mark.parametrize("body", [
    {"quiet_start": "12:30"}, {"quiet_start": "25:00", "quiet_end": "12:00"},
    {"zone": "../bad"}, {"zone": "America"}, {"blackout_start": 10, "blackout_end": 9},
    {"pause_all": "false"}, {"review_before": 0}, {"level": "publish"},
])
def test_invalid_controls_are_rejected(body):
    with pytest.raises(ValueError):
        gov.Controls.model_validate(body)


def test_every_hold_is_worded_in_both_languages():
    import re

    arabic = re.compile("[\u0600-\u06ff]")
    for code, (english, translated) in gov._WORDS.items():
        assert english and not arabic.search(english), code
        assert arabic.search(translated), code
        assert english in gov.REASONS[code] and translated in gov.REASONS[code], code


async def test_every_http_write_is_refused_while_paused_but_reads_still_work(monkeypatch, tmp_path):
    from kazma_core.x_api import ai_budget, audit
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_core.x_api.config import XCredentials

    requests = []
    store = audit.XAuditLog(tmp_path / "audit.db")
    monkeypatch.setattr(audit, "_audit", store)
    real = httpx.AsyncClient

    async def response(request):
        requests.append(request.method)
        return httpx.Response(200, json={"data": {"id": "1"}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real(transport=httpx.MockTransport(response)))
    monkeypatch.setattr(ai_budget, "reserve_read", lambda *args, **kwargs: None)
    monkeypatch.setattr(gov, "load_policy", lambda: gov.Policy(pause_all=True))
    client = XClient(XCredentials("a", "b", "c", "d"))
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        with pytest.raises(XApiError, match="paused") as error:
            await client._request(method, "/2/test", json_body={"text": "never log this"})
        assert error.value.outcome == "not_sent"
    entries = store.query(action="policy_hold")
    assert len(entries) == 4
    for entry in entries:
        assert entry["policy_code"] == "pause_all" and entry["stage"] == "transport"
        assert "paused" in entry["error_detail"] and "متوقفة" in entry["error_detail"]
        assert "never log this" not in str(entry) and not entry["request_body"] and not entry["endpoint"]
    await client.verify_credentials()
    assert requests == ["GET"]
    monkeypatch.setattr(gov, "load_policy", gov.Policy)
    await client._request("POST", "/2/test")
    assert requests == ["GET", "POST"]


@pytest.mark.parametrize("committed", [False, True])
def test_failed_audit_commit_keeps_exactly_one_scoped_receipt_after_restart(tmp_path, monkeypatch, committed):
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api import audit, publication_store

    path = tmp_path / "audit.db"
    primary = audit.XAuditLog(path)
    secondary = tmp_path / "publication.db"
    monkeypatch.setattr(audit, "_audit", primary)
    ledger = publication_store._PublicationStore(secondary)
    monkeypatch.setattr(publication_store, "get_publication_store", lambda: ledger)
    real = primary.log

    def ambiguous(**kwargs):
        if committed:
            real(**kwargs)
        raise OSError("lost response")

    monkeypatch.setattr(primary, "log", ambiguous)
    with tenant_scope("east"):
        assert gov.record_hold("private reason", "private stage", "private operation") == "private reason"
        gov.record_hold(gov.REASONS["quiet_hours"], "claim", "a" * 32)
        assert len(ledger.hold_receipts(tenant_id="east", operation_id=None, limit=10)) == 2
    ledger = publication_store._PublicationStore(secondary)
    monkeypatch.setattr(audit, "_audit", audit.XAuditLog(path))
    with tenant_scope("west"):
        assert not audit.query_x_audit()
        assert not audit.purge_x_audit(older_than_days=-1)
    with tenant_scope("east"):
        rows = audit.query_x_audit(action="policy_hold", status="held")
        assert len(rows) == 2 and "private" not in str(rows)
        assert {row["policy_code"] for row in rows} == {"quiet_hours", "other"}
        assert len(audit.query_x_audit(limit=1)) == 1
        assert len(audit.query_x_audit(operation_id="a" * 32)) == 1
        assert not audit.query_x_audit(tweet_id="123")
        assert not audit.query_x_audit(action="post")
        assert not audit.query_x_audit(status="success")
        assert audit.purge_x_audit(older_than_days=-1) >= 2
        assert not audit.query_x_audit()


def test_unavailable_hold_stores_never_release_a_write(monkeypatch, caplog):
    from kazma_core.x_api import audit, publication_store

    def unavailable():
        raise OSError("unavailable")

    monkeypatch.setattr(gov, "load_policy", lambda: gov.Policy(pause_all=True))
    monkeypatch.setattr(audit, "get_x_audit", unavailable)
    monkeypatch.setattr(publication_store, "get_publication_store", unavailable)
    assert gov.hold_reason(gov.Action(), stage="reserve") == gov.REASONS["pause_all"]
    assert "neither store" in caplog.text


def test_hold_audit_is_space_bound_and_keeps_free_text_out(tmp_path, monkeypatch):
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api import audit

    store = audit.XAuditLog(tmp_path / "audit.db")
    monkeypatch.setattr(audit, "_audit", store)
    with tenant_scope("one"):
        gov.record_hold("private reason", "reserve")
        assert store.query()[0]["policy_code"] == "other"
        assert "private reason" not in str(store.query())
    with tenant_scope("two"):
        assert not store.query()
        monkeypatch.setenv("KAZMA_X_SHADOW", "1")
        gov.record_hold(gov.REASONS["opt_out"], "reply")
        assert not store.query()
