"""The order a send goes through, step by step, and where each stop ends it.

A send to X cannot be taken back, so the order is the safety: check, claim
(stored as sending before any request), check again on the claim, send once,
store the result. Each case below stops one step and names every step that
ran: one that moved past another, ran twice or was left out changes the list.
"""

from __future__ import annotations

import asyncio
import functools
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from kazma_core.x_api import config, publication_service, reply_store, schedule
from kazma_core.x_api.client import XApiError
from kazma_core.x_api.config import XConfig, XCredentials
from kazma_core.x_api.governance import REASONS
from kazma_core.x_api.publication_store import PublicationPolicyError, get_publication_store

KEYS = XCredentials("k", "s", "t", "ts")
ACCOUNT = XConfig(enabled=True, credentials=KEYS, handle="kazma", account_id="101", verified_username="kazma",
                  max_posts_per_day=5, max_posts_per_month=10, max_mentions=2, max_cashtags=1, max_hashtags=4,
                  max_chars=280, duplicate_window_days=30, kill_switch=False, audience="public")

READ = ["x_tenant_id", "get_publication_store", "get"]
BEFORE_CLAIM = ["hold_reason claim", "_config", "evaluate_post"]
ON_THE_CLAIM = ["_config", "source_review_hold"]
CAPS = ["evaluate_post", "validate_claim_caps"]
SETTLE = ["_project_pending", "get"]
WHOLE = [*READ, *BEFORE_CLAIM, "claim", *ON_THE_CLAIM, *CAPS, "hold_reason dispatch", "SEND", "confirm", *SETTLE]
TO_THE_SEND = WHOLE[:WHOLE.index("SEND") + 1]


@pytest.fixture
def steps(monkeypatch):
    """The real service and store. Every step off the loop is written down in
    order, and answers what ``world.answers`` says for it."""
    ran: list[str] = []
    world = SimpleNamespace(ran=ran, answers={}, configs=[ACCOUNT], send=[], client_error=None)

    class _Recorded:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def to_thread(self, func, *args, **kwargs):
            inner = func.func if isinstance(func, functools.partial) else func
            name = inner.__name__
            if name == "record_hold":
                name = f"record_hold {args[1]}"
            elif name == "hold_reason":
                name = f"hold_reason {kwargs['stage']}"
            elif name == "fail":
                name = f"fail {kwargs['outcome']}"
            ran.append(name)
            answer = world.answers.get(name)
            if isinstance(answer, list):
                answer = answer.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            if answer is not None:
                return answer
            return await asyncio.to_thread(func, *args, **kwargs)

    class _Client:
        async def create_tweet(self, text, *, reply_to_id=""):
            ran.append("SEND")
            if world.client_error is not None:
                raise world.client_error
            return {"id": "901"}

        async def delete_tweet(self, tweet_id):
            ran.append("SEND")

        async def repost_post(self, account_id, tweet_id):
            ran.append("SEND")

    monkeypatch.setattr(config, "get_x_config", lambda: world.configs.pop(0) if len(world.configs) > 1 else world.configs[0])
    monkeypatch.setattr(schedule, "x_schedule_enabled", lambda: world.answers.get("schedule_on", True))
    monkeypatch.setattr(publication_service, "asyncio", _Recorded())
    monkeypatch.setattr(publication_service, "_client", lambda cfg: _Client())
    return world


def _booked(*, due_at: float = 0, origin: str = "schedule", metadata: dict | None = None, kind: str = "post") -> str:
    from kazma_core.x_api.account_binding import credential_revision

    return get_publication_store().reserve(
        tenant_id="default", account_id="101", credential_revision=credential_revision(KEYS), idempotency_key="one",
        text="Reviewed", reply_to_id="" if kind == "post" else "77", due_at=due_at or time.time() - 1, max_day=5,
        max_month=10, duplicate_days=30, origin=origin, metadata=metadata or {}, kind=kind)["id"]


async def _run(world, ident: str, *steps: str) -> dict:
    ok, result = await publication_service._dispatch_operation(ident)
    assert world.ran == list(steps)
    assert ok == (result["outcome"] == "confirmed")
    return result


def _row(ident: str) -> dict:
    return get_publication_store().get(ident, tenant_id="default")


async def test_a_post_goes_through_every_step_once_in_order(steps):
    ident = _booked()
    assert (await _run(steps, ident, *WHOLE))["state"] == "published"
    assert [event["state"] for event in get_publication_store().events(ident, tenant_id="default")][-2:] == [
        "sending", "published"]


@pytest.mark.parametrize("kind,before,after", [
    ("repost", "evaluate_post", ["validate_claim_caps"]), ("delete", "evaluate_delete", []),
])
async def test_a_repost_and_a_delete_keep_the_order_of_a_post(steps, kind, before, after):
    ident = _booked(kind=kind, origin="delete" if kind == "delete" else "schedule")
    result = await _run(steps, ident, *READ, "hold_reason claim", "_config", before, "claim", *ON_THE_CLAIM, *after,
                        "hold_reason dispatch", "SEND", "confirm", *SETTLE)
    assert result["state"] == "published"


POLICY_NO = SimpleNamespace(allow=False, reason="Over the limit.")
POLICY_YES = SimpleNamespace(allow=True, reason="")


@pytest.mark.parametrize("change,ran,state", [
    ({"hold_reason claim": REASONS["pause_all"]},
     [*READ, "hold_reason claim", "hold", *SETTLE], "awaiting_approval"),
    ({"late": True}, [*READ, "hold_reason claim", "record_hold claim", "hold", *SETTLE], "awaiting_approval"),
    ({"account": ["999"]}, [*READ, *BEFORE_CLAIM[:2], "record_hold claim", "hold", *SETTLE], "awaiting_approval"),
    ({"schedule_on": False}, [*READ, *BEFORE_CLAIM[:2], "record_hold claim"], "scheduled"),
    ({"evaluate_post": [POLICY_NO]}, [*READ, *BEFORE_CLAIM, "record_hold claim", "hold", *SETTLE], "awaiting_approval"),
    ({"claim": PublicationPolicyError("cap")},
     [*READ, *BEFORE_CLAIM, "claim", "record_hold claim", "hold", *SETTLE], "awaiting_approval"),
], ids=["controls", "missed", "account", "switch", "policy", "caps"])
async def test_a_stop_before_the_claim_claims_nothing(steps, change, ran, state):
    change = dict(change)
    ident = _booked(due_at=time.time() - 400 if change.pop("late", False) else 0)
    steps.configs = [replace(ACCOUNT, account_id=item) for item in change.pop("account", [])] or steps.configs
    steps.answers = change
    result = await _run(steps, ident, *ran)
    assert result["outcome"] == "not_sent" and _row(ident)["state"] == state
    assert not _row(ident)["attempts"]


async def test_a_claim_another_worker_took_is_only_read(steps):
    ident = _booked()
    get_publication_store().claim(ident, owner="other", tenant_id="default", account_id="101",
                                  credential_revision=_row(ident)["credential_revision"])
    # Read as it was before the other worker claimed it.
    steps.answers = {"get": [{**_row(ident), "state": "scheduled"}, None]}
    result = await _run(steps, ident, *READ, *BEFORE_CLAIM, "claim", "get")
    assert result["replayed"] and _row(ident)["owner"] == "other"


@pytest.mark.parametrize("change,ran,state", [
    ({"source_review_hold": REASONS["source_changed"]},
     [*ON_THE_CLAIM, "record_hold dispatch", "fail not_sent", *SETTLE], "awaiting_approval"),
    ({"audience": True}, [*ON_THE_CLAIM, "record_hold dispatch", "fail not_sent", *SETTLE], "awaiting_approval"),
    ({"account": True}, [*ON_THE_CLAIM, "record_hold dispatch", "fail not_sent", *SETTLE], "failed_permanent"),
    ({"evaluate_post": [POLICY_YES, POLICY_NO]},
     [*ON_THE_CLAIM, *CAPS, "record_hold dispatch", "fail not_sent", *SETTLE], "failed_permanent"),
    ({"validate_claim_caps": PublicationPolicyError("cap")},
     [*ON_THE_CLAIM, *CAPS, "record_hold dispatch", "fail not_sent", *SETTLE], "failed_permanent"),
    ({"validate_claim_caps": False},
     [*ON_THE_CLAIM, *CAPS, "record_hold dispatch", "fail not_sent", *SETTLE], "failed_permanent"),
    ({"hold_reason dispatch": REASONS["pause_all"]},
     [*ON_THE_CLAIM, *CAPS, "hold_reason dispatch", "fail not_sent", *SETTLE], "awaiting_approval"),
    ({"source_review_hold": OSError("disk")}, [*ON_THE_CLAIM, "fail unknown", *SETTLE], "outcome_unknown"),
], ids=["source", "audience", "account", "policy", "caps", "lost-claim", "controls", "unreadable"])
async def test_a_stop_on_the_claim_ends_it_without_a_send(steps, change, ran, state):
    change = dict(change)
    ident = _booked(metadata={"expected_audience": "public"})
    if change.pop("audience", False):
        steps.configs = [ACCOUNT, replace(ACCOUNT, audience="protected")]
    if change.pop("account", False):
        steps.configs = [ACCOUNT, replace(ACCOUNT, account_id="999")]
    steps.answers = change
    result = await _run(steps, ident, *READ, *BEFORE_CLAIM, "claim", *ran)
    assert "SEND" not in steps.ran and result["state"] == _row(ident)["state"] == state


@pytest.mark.parametrize("error,outcome,state", [
    (XApiError("Refused", status=403), "rejected", "failed_permanent"),
    (XApiError("Slow down", status=429), "rejected", "deferred"),
    (XApiError("Not reached", outcome="not_sent"), "not_sent", "deferred"),
    (XApiError("No answer", outcome="unknown"), "unknown", "outcome_unknown"),
    (KeyError("a mistake"), "unknown", "outcome_unknown"),
], ids=["refused", "rate", "unreached", "lost", "mistake"])
async def test_a_send_that_fails_is_stored_as_what_is_known(steps, error, outcome, state):
    ident = _booked()
    steps.client_error = error
    result = await _run(steps, ident, *TO_THE_SEND, f"fail {outcome}", *SETTLE)
    assert result["state"] == state and steps.ran.count("SEND") == 1


async def test_an_interrupted_send_is_stored_as_unknown_before_it_is_raised(steps):
    ident = _booked()
    steps.client_error = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await publication_service._dispatch_operation(ident)
    assert steps.ran == [*TO_THE_SEND, "fail unknown", "_project_pending"]
    assert _row(ident)["state"] == "outcome_unknown"


@pytest.mark.parametrize("confirmed", [False, OSError("disk")], ids=["refused", "failed"])
async def test_a_confirmation_the_store_refused_never_sends_again(steps, confirmed):
    ident = _booked()
    steps.answers = {"confirm": confirmed}
    result = await _run(steps, ident, *TO_THE_SEND, "confirm")
    assert result["repair_needed"] and result["tweet_id"] == "901"


async def test_a_reply_is_checked_against_its_stored_draft_between_the_account_and_the_caps(steps, monkeypatch):
    record = SimpleNamespace(decision={}, status="sending", draft_text="Reviewed", summon_text="")
    stored = {"9": record}

    class _Replies:
        def get(self, ident):
            return stored.get(ident)

    def get_reply_store():
        return _Replies()

    monkeypatch.setattr(reply_store, "get_reply_store", get_reply_store)
    head = [*READ, *BEFORE_CLAIM, "_reply_limits", "claim", *ON_THE_CLAIM, "get_reply_store", "get"]
    meta = {"summon_id": "9", "approval_actor": "owner"}
    ended = ["record_hold reply", "fail not_sent", *SETTLE]
    checks = ["binding_hold", "evidence_binding_hold", "dispatch_hold"]
    for at, check in enumerate(checks):
        steps.ran.clear()
        steps.answers = {**dict.fromkeys(checks[:at], ""), check: REASONS["unavailable"]}
        ident = _booked(origin="reply", metadata=meta)
        await _run(steps, ident, *head, *checks[:at + 1], *ended)
        assert _row(ident)["state"] == "failed_permanent"
        _forget(ident)
    steps.ran.clear()
    stored.clear()
    ident = _booked(origin="reply", metadata=meta)
    await _run(steps, ident, *head, *ended)
    _forget(ident)
    steps.ran.clear()
    stored["9"] = record
    steps.answers = {**dict.fromkeys(checks, ""), "_project_pending": {"failed": []}}
    ident = _booked(origin="reply", metadata=meta)
    await _run(steps, ident, *head, *checks, "evaluate_post", "_reply_limits", "validate_claim_caps",
               "hold_reason dispatch", "SEND", "confirm", *SETTLE)


def _forget(ident: str) -> None:
    """The next case books the same text again."""
    with get_publication_store()._connection(transaction=True) as conn:
        conn.execute("DELETE FROM x_operations WHERE id = ?", (ident,))
