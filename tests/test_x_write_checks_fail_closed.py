"""A check that cannot read what it decides by refuses the X write.

Three checks stand before a write: the publishing controls (``hold_reason``),
the last look inside the HTTP client (``transport_hold``) and the recipient's
permission (``reply_hold``). Each names what reading a store, a saved value or
a row can raise, and answers "refused" for it. Anything they do not name is a
mistake in the code: it is raised, and nothing is sent then either.
"""

from __future__ import annotations

import json
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest

from kazma_core.config_store import get_config_store
from kazma_core.x_api import config, consent
from kazma_core.x_api import governance as gov
from kazma_core.x_api.account_binding import credential_revision
from kazma_core.x_api.client import XClient, XWriteHeld
from kazma_core.x_api.config import XConfig, XCredentials
from kazma_core.x_api.operation_context import operation_scope
from kazma_core.x_api.publication_store import get_publication_store

KEYS = XCredentials("k", "s", "t", "ts")
SIGNED = credential_revision(KEYS)
RECIPIENT = "a" * 64
UNAVAILABLE = gov.REASONS["unavailable"]


def _store_failures() -> list[Exception]:
    from kazma_core.config_availability import ConfigStoreUnavailableError
    from kazma_core.spaces.scope import NoSpaceBound

    found: list[Exception] = [sqlite3.OperationalError("database is locked"), OSError("disk refused"),
                              ConfigStoreUnavailableError(), NoSpaceBound("no space"), PermissionError("no tenant")]
    try:
        import psycopg
    except ImportError:
        return found
    return [*found, psycopg.OperationalError("server closed the connection")]


STORE_FAILURES = _store_failures()

#: A saved policy that is not one: the wrong type, a value of the wrong type, a
#: field this version does not know, a level, a zone or a window that cannot be.
MALFORMED_POLICIES = [
    [], "paused", 1, {"pause_all": "false"}, {"unknown_field": True}, {"level": "publish"}, {"zone": "Nowhere/City"},
    {"zone": "America"}, {"quiet_start": "22:00"}, {"history_days": 5}, {"permission_account": "101"},
]


def _raises(error: BaseException):
    def fail(*_args, **_kwargs):
        raise error

    return fail


@pytest.fixture
def account(monkeypatch):
    cfg = XConfig(enabled=True, credentials=KEYS, handle="kazma", account_id="101", verified_username="kazma",
                  max_posts_per_day=5, max_posts_per_month=10, max_mentions=2, max_cashtags=1, max_hashtags=4,
                  max_chars=280, duplicate_window_days=30, kill_switch=False)
    monkeypatch.setattr(config, "get_x_config", lambda: cfg)
    return cfg


def _save_policy(value) -> None:
    get_config_store().set(gov.CONTROL_KEY, value, category="connectors")


# ── the publishing controls ──────────────────────────────────────────────


def test_readable_controls_allow_so_the_refusals_below_mean_something():
    assert gov.hold_reason(gov.Action(scheduled=True)) == ""
    _save_policy(gov.Policy(quiet_start="01:00", quiet_end="02:00").model_dump())
    assert gov.hold_reason(gov.Action(), stage="claim") == ""


@pytest.mark.parametrize("error", STORE_FAILURES, ids=lambda e: type(e).__name__)
def test_controls_whose_store_fails_refuse(monkeypatch, error):
    monkeypatch.setattr("kazma_core.config_store.get_config_store", _raises(error))
    assert gov.hold_reason(gov.Action()) == UNAVAILABLE


@pytest.mark.parametrize("saved", MALFORMED_POLICIES, ids=repr)
def test_malformed_controls_refuse(saved):
    _save_policy(saved)
    assert gov.hold_reason(gov.Action()) == UNAVAILABLE
    assert gov.hold_reason(gov.Action(), stage="reserve") == UNAVAILABLE


def test_a_time_no_clock_can_show_refuses():
    _save_policy(gov.Policy(quiet_start="01:00", quiet_end="02:00").model_dump())
    for moment in (float("inf"), float("nan"), 1e20):
        assert gov.hold_reason(gov.Action(scheduled=True, due_at=moment)) == UNAVAILABLE


# ── the last look, inside the HTTP client ────────────────────────────────


def _claimed(*, origin: str = "immediate", metadata: dict | None = None) -> dict:
    store = get_publication_store()
    row = store.reserve(tenant_id="default", account_id="101", credential_revision=SIGNED, idempotency_key="one",
                        text="Reviewed", reply_to_id="", due_at=time.time() - 1, max_day=5, max_month=10,
                        duplicate_days=30, origin=origin, metadata=metadata or {})
    return store.claim(row["id"], owner="here", tenant_id="default", account_id="101", credential_revision=SIGNED)


def _last_look(row: dict) -> str:
    with operation_scope(row["id"]):
        return gov.transport_hold(signed_revision=SIGNED)


def _serve(monkeypatch, row) -> None:
    """The publication store answers with *row* (None: no such operation)."""
    monkeypatch.setattr(get_publication_store(), "get", lambda ident, tenant_id: row)


def test_a_claimed_row_passes_the_last_look(account):
    assert _last_look(_claimed()) == ""


@pytest.mark.parametrize("error", STORE_FAILURES, ids=lambda e: type(e).__name__)
def test_the_last_look_refuses_when_the_publication_store_fails(account, monkeypatch, error):
    row = _claimed()
    monkeypatch.setattr(get_publication_store(), "get", _raises(error))
    assert _last_look(row) == UNAVAILABLE


@pytest.mark.parametrize("saved", MALFORMED_POLICIES, ids=repr)
def test_the_last_look_refuses_on_malformed_controls(account, saved):
    row = _claimed()
    _save_policy(saved)
    assert _last_look(row) == UNAVAILABLE


def test_the_last_look_refuses_without_the_row_or_one_of_its_columns(account, monkeypatch):
    row = _claimed()
    _serve(monkeypatch, None)
    assert _last_look(row) == UNAVAILABLE
    # Every column the check reads: taken away one at a time.
    for column in ("state", "lease_until", "origin", "due_at", "created_at", "metadata", "account_id",
                   "credential_revision"):
        left = {key: value for key, value in row.items() if key != column}
        if column == "created_at":
            left.pop("reviewed_at", None)
        _serve(monkeypatch, left)
        assert _last_look(row) == UNAVAILABLE, column


@pytest.mark.parametrize("change", [
    {"metadata": "{not json"}, {"metadata": "[1]"}, {"metadata": "null"}, {"lease_until": None}, {"lease_until": "soon"},
    {"due_at": None}, {"metadata": '{"source_review": {"manifest": "x"}}'}, {"metadata": '{"source_review": [1]}'},
    {"metadata": '{"media_ids": 5}'}, {"origin": "reply"},
], ids=lambda change: json.dumps(change))
def test_the_last_look_refuses_a_row_that_is_not_as_written(account, monkeypatch, change):
    row = _claimed()
    _serve(monkeypatch, {**row, **change})
    assert _last_look(row) == UNAVAILABLE


def _record(**changes):
    return SimpleNamespace(**{"status": "sending", "draft_text": "Reviewed", "summon_text": "@kazma help me",
                              "decision": {"summon_context": {"recipient_facts": ALLOWED}}, **changes})


def test_the_last_look_passes_an_approved_reply_and_refuses_a_missing_or_damaged_one(account, monkeypatch):
    row = _claimed(origin="reply", metadata={"summon_id": "9", "approval_actor": "owner"})
    stored = {"9": _record()}
    replies = SimpleNamespace(get=stored.get, is_suppressed=lambda key: False, unread_for=lambda **_: None)
    monkeypatch.setattr("kazma_core.x_api.reply_store.get_reply_store", lambda: replies)
    monkeypatch.setattr("kazma_core.x_api.approval.binding_hold", lambda basis: "")
    assert _last_look(row) == ""
    stored["9"] = _record(decision={})  # nobody knows who it goes to, or whether they said stop
    assert _last_look(row) == gov.REASONS["recipient"]
    for record in (None, _record(status="awaiting_approval"), _record(draft_text="Another"), _record(decision=[]),
                   _record(decision={"checks": ["evidence"]}), _record(decision={"checks": 5}),
                   _record(decision={"summon_context": "text"}),
                   _record(decision={"checks": [{"check": "evidence", "claims": [
                       {"kind": "fact", "source_ids": [["unhashable"]]}]}]})):
        stored["9"] = record
        assert _last_look(row) == UNAVAILABLE, record


@pytest.fixture
def wire(monkeypatch):
    """The real HTTP client against a transport that only counts."""
    sent: list[str] = []

    async def receive(request):
        sent.append(request.method)
        return httpx.Response(201, json={"data": {"id": "901"}})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(receive)))
    return sent


async def test_nothing_leaves_the_client_when_a_check_cannot_read(account, monkeypatch, wire):
    row = _claimed()
    client = XClient(KEYS)

    async def post() -> None:
        with operation_scope(row["id"]):
            await client._request("POST", "/2/tweets", json_body={"text": "Reviewed"})

    async def refused() -> None:
        with pytest.raises(XWriteHeld) as held:
            await post()
        assert held.value.outcome == "not_sent" and not wire

    with monkeypatch.context() as broken:
        broken.setattr(gov, "load_policy", _raises(sqlite3.OperationalError("database is locked")))
        await refused()
    with monkeypatch.context() as broken:
        broken.setattr(gov, "load_policy", lambda: gov.Policy.model_validate(["not a policy"]))
        await refused()
    with monkeypatch.context() as broken:
        _serve(broken, None)
        await refused()
    with monkeypatch.context() as broken:
        _serve(broken, {key: value for key, value in row.items() if key != "lease_until"})
        await refused()
    await post()
    assert wire == ["POST"]


async def test_an_error_no_check_names_is_raised_and_sends_nothing(account, monkeypatch, wire):
    """The other half of naming them: what is not named is not swallowed, and
    it still cannot let a write through."""
    class _Mistake(Exception):
        pass

    row = _claimed()
    monkeypatch.setattr(gov, "load_policy", _raises(_Mistake("a mistake in the code")))
    with pytest.raises(_Mistake):
        gov.hold_reason(gov.Action())
    with pytest.raises(_Mistake):
        with operation_scope(row["id"]):
            await XClient(KEYS)._request("POST", "/2/tweets", json_body={"text": "Reviewed"})
    assert not wire


# ── the recipient's permission ───────────────────────────────────────────

ALLOWED = {"recipient": RECIPIENT, "requested": True, "account_id": "101"}
UNKNOWN = gov.REASONS["permission_unknown"]


@pytest.fixture
def permitted(account, monkeypatch):
    """Everything an automatic reply needs, so a refusal below has one cause."""
    _save_policy(gov.Policy(permission_account="101", permission_at=1, disclosure_confirmed=True).model_dump())
    replies = SimpleNamespace(is_suppressed=lambda key: False, unread_for=lambda **_: None)
    monkeypatch.setattr("kazma_core.x_api.reply_store.get_reply_store", lambda: replies)
    assert consent.reply_hold(ALLOWED, automatic=True) == ""
    return replies


@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("error", STORE_FAILURES, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("read", ["is_suppressed", "unread_for"])
def test_an_opt_out_list_that_cannot_be_read_refuses(permitted, monkeypatch, error, automatic, read):
    monkeypatch.setattr(permitted, read, _raises(error))
    assert consent.reply_hold(ALLOWED, automatic=automatic) == UNKNOWN


@pytest.mark.parametrize("saved", MALFORMED_POLICIES, ids=repr)
def test_a_malformed_permission_record_refuses(permitted, saved):
    _save_policy(saved)
    assert consent.reply_hold(ALLOWED, automatic=True) == UNKNOWN


@pytest.mark.parametrize("error", STORE_FAILURES, ids=lambda e: type(e).__name__)
def test_a_permission_record_whose_store_fails_refuses(permitted, monkeypatch, error):
    monkeypatch.setattr("kazma_core.config_store.get_config_store", _raises(error))
    assert consent.reply_hold(ALLOWED, automatic=True) == UNKNOWN


def test_missing_or_damaged_recipient_facts_never_allow_an_automatic_reply(permitted):
    for key in ALLOWED:
        facts = {name: value for name, value in ALLOWED.items() if name != key}
        assert consent.reply_hold(facts, automatic=True), key
    for damaged in ([], "text", None, 5):
        assert consent.reply_hold(damaged, automatic=True) == UNKNOWN
        assert consent.reply_hold(damaged, automatic=False) == UNKNOWN
    assert consent.reply_hold({**ALLOWED, "recipient": ["a"]}, automatic=True)
    assert consent.reply_hold({**ALLOWED, "requested": "yes"}, automatic=True) == gov.REASONS["intent"]
