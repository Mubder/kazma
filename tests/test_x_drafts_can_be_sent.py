"""A reviewed draft can still be sent, and what holds one for a reason still does.

A saved draft's key names the draft, so whatever became of its first post or
booking stays under it. One that ended without reaching X (refused, cancelled)
must not keep the draft from being posted or booked again; one that may be on
X must. The same for its sources: their age, or a version nobody recorded, is
told to the person sending it, while a source that changed stops everyone and
an old one stops a send nobody is watching.

X is never contacted: the client is a fake, or its transport is.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from kazma_core.x_api.client import XApiError
from kazma_core.x_api.governance import REASONS
from tests.test_x_drafting_references import _note, drafting, library  # noqa: F401 -- the fixtures
from tests.test_x_publication_service import env  # noqa: F401 -- the fixture

KEY = "proposal:draft"
_ASYNC_CLIENT = httpx.AsyncClient


def _soon(seconds: float = 3600) -> float:
    return time.time() + seconds


def _row(store, result):
    return store.get(result["operation_id"], tenant_id="default")


def _make_due(store, ident):
    with store._connection(transaction=True) as conn:
        conn.execute("UPDATE x_operations SET due_at = ? WHERE id = ?", (time.time() - 1, ident))


# ── A draft's first try ended ────────────────────────────────────────────────


@pytest.mark.parametrize("error", [XApiError("Slow down", status=429), XApiError("No route", outcome="not_sent")],
                         ids=["refused", "unreached"])
async def test_a_draft_x_refused_can_be_scheduled(env, error):  # noqa: F811
    service, store, _, _, state = env
    state["error"] = error
    ok, first = await service.publish(text="Harbor note", idempotency_key=KEY, metadata={"proposal_id": "draft"})
    assert not ok and first["state"] == "failed_permanent"
    ok, booked = service.schedule(text="Harbor note", fire_at=_soon(), idempotency_key=KEY)
    assert ok, booked
    assert booked["operation_id"] != first["operation_id"] and _row(store, booked)["state"] == "scheduled"
    assert _row(store, first)["state"] == "failed_permanent" and len(state["calls"]) == 1


@pytest.mark.parametrize("state_of_the_first", ["unknown", "published", "sending", "booked"])
async def test_a_draft_that_may_be_on_x_is_not_scheduled(env, state_of_the_first):  # noqa: F811
    service, store, _, _, state = env
    if state_of_the_first == "booked":
        assert service.schedule(text="Harbor note", fire_at=_soon(), idempotency_key=KEY)[0]
    else:
        state["error"] = None if state_of_the_first == "published" else XApiError("lost", outcome="unknown")
        _, first = await service.publish(text="Harbor note", idempotency_key=KEY, metadata={"proposal_id": "draft"})
        if state_of_the_first == "sending":
            with store._connection(transaction=True) as conn:
                conn.execute("UPDATE x_operations SET state = 'sending' WHERE id = ?", (first["operation_id"],))
    before = len(store.list_operations(tenant_id="default"))
    ok, refused = service.schedule(text="Harbor note", fire_at=_soon(7200), idempotency_key=KEY)
    assert not ok and refused["error"]
    assert len(store.list_operations(tenant_id="default")) == before


async def test_a_refused_post_now_can_be_asked_again_and_is_sent_once(env):  # noqa: F811
    service, _, _, _, state = env
    post = dict(text="Harbor note", idempotency_key=KEY, metadata={"proposal_id": "draft"})
    state["error"] = XApiError("Slow down", status=429)
    assert not (await service.publish(**post))[0]
    state["error"] = None
    ok, sent = await service.publish(**post)
    assert ok and sent["posted"] is True
    ok, again = await service.publish(**post)
    assert again["replayed"] and again["operation_id"] == sent["operation_id"]
    assert len(state["calls"]) == 2  # the refused one and the one that went


async def test_an_unknown_post_now_is_never_sent_again(env):  # noqa: F811
    service, _, _, _, state = env
    post = dict(text="Harbor note", idempotency_key=KEY, metadata={"proposal_id": "draft"})
    state["error"] = XApiError("lost", outcome="unknown")
    await service.publish(**post)
    state["error"] = None
    ok, again = await service.publish(**post)
    assert not ok and again["outcome"] == "unknown" and len(state["calls"]) == 1


async def test_a_key_that_names_one_request_answers_what_became_of_it(env):  # noqa: F811
    service, _, _, _, state = env
    state["error"] = XApiError("Refused", status=403)
    _, first = await service.publish(text="Typed here", idempotency_key="one-click")
    state["error"] = None
    ok, again = await service.publish(text="Typed here", idempotency_key="one-click")
    assert not ok and again["operation_id"] == first["operation_id"] and len(state["calls"]) == 1


async def test_a_draft_whose_booking_was_cancelled_can_be_posted_now(env):  # noqa: F811
    service, _, _, _, state = env
    ok, booked = service.schedule(text="Harbor note", fire_at=_soon(), idempotency_key=KEY)
    assert ok
    post = dict(text="Harbor note", idempotency_key=KEY, metadata={"proposal_id": "draft"})
    ok, refused = await service.publish(**post)  # still booked: posting it too would send it twice
    assert not ok and refused["outcome"] == "not_sent" and not state["calls"]
    assert service.cancel_schedule(booked["id"])
    ok, sent = await service.publish(**post)
    assert ok and sent["posted"] is True and len(state["calls"]) == 1


def _receipt(cfg, media_id):
    from kazma_core.x_api.media_receipts import _finish, _start

    _finish(cfg, _start(cfg, b"photo " + media_id.encode(), "tweet_image", "Harbor"),
            {"media_id": media_id, "expires_after_secs": 80000})


def test_a_cancelled_booking_can_be_booked_with_another_picture(env):  # noqa: F811
    service, store, _, _, state = env
    for media_id in ("111", "222"):
        _receipt(state["cfg"], media_id)

    def book(media_id, **more):
        return service.schedule(text="Harbor photo", fire_at=_soon(), idempotency_key=KEY,
                                metadata={"media_ids": [media_id], **more})

    ok, first = book("111")
    assert ok, first
    ok, refused = book("222")  # the first picture is still booked
    assert not ok and "already bound" in refused["error"]
    assert service.cancel_schedule(first["id"])
    ok, second = book("222")
    assert ok, second
    assert json.loads(_row(store, second)["metadata"])["media_ids"] == ["222"]
    assert _row(store, first)["state"] == "cancelled"


def test_an_ended_key_still_names_its_own_words(env):  # noqa: F811
    service, _, _, _, _ = env
    ok, first = service.schedule(text="Harbor note", fire_at=_soon(), idempotency_key=KEY)
    assert ok and service.cancel_schedule(first["id"])
    ok, refused = service.schedule(text="Other words", fire_at=_soon(), idempotency_key=KEY)
    assert not ok and "already bound" in refused["error"]


def test_a_cancelled_repost_can_be_booked_again_for_the_same_time(env):  # noqa: F811
    service, _, _, _, _ = env
    at = _soon()
    ok, first = service.schedule_repost(tweet_id="1999000000000000001", fire_at=at)
    assert ok and service.schedule_repost(tweet_id="1999000000000000001", fire_at=at)[1]["operation_id"] == first["operation_id"]
    assert service.cancel_schedule(first["id"])
    ok, again = service.schedule_repost(tweet_id="1999000000000000001", fire_at=at)
    assert ok and again["operation_id"] != first["operation_id"]


# ── What a draft was written from ────────────────────────────────────────────


@pytest.fixture
def sourced(env, tmp_path, monkeypatch):  # noqa: F811
    """A saved draft written from one reference file, which can be made *days* old."""
    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.x_api import references, stance

    service, store, _, _, state = env
    path = tmp_path / "harbor.txt"
    path.write_text("يغلق الميناء عند الثامنة", encoding="utf-8")
    cfg = replace(stance.get_reply_config(), drafting_references=(str(path),))
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    artifacts = ArtifactStore(tmp_path / "drafts.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: artifacts)

    def age(days: float) -> None:
        os.utime(path, (time.time() - days * 86400,) * 2)

    def draft(text: str = "Harbor closes at eight.", reference: dict | None = None) -> dict:
        source = reference or references.load_references((str(path),))[0].summary()
        item = artifacts.save_proposal("default", "", "x_posts", [text], reviews=[{"references": [source]}])["items"][0]
        return dict(text=text, idempotency_key="proposal:" + item["id"], metadata={"proposal_id": item["id"]})

    def later(days: float) -> None:
        """The sources are read again *days* from now."""
        monkeypatch.setattr(references, "time", SimpleNamespace(time=lambda: time.time() + days * 86400))

    def old_reference() -> dict:
        return {"name": path.name, "path": str(path), "chars": 24}  # what a review kept until 2026-12

    return SimpleNamespace(service=service, store=store, state=state, path=path, age=age, draft=draft, later=later,
                           old_reference=old_reference)


def _told(result) -> tuple[str, str]:
    return result["notice"]["en"], result["notice"]["ar"]


async def test_a_person_posting_from_an_old_reference_is_told_its_age_and_not_stopped(sourced):
    sourced.age(40.5)
    ok, sent = await sourced.service.publish(**sourced.draft())
    assert ok and len(sourced.state["calls"]) == 1
    for words in _told(sent):
        assert "40" in words and "30" in words
    sourced.age(3)
    ok, fresh = await sourced.service.publish(**sourced.draft("Another note."))
    assert ok and "notice" not in fresh  # a fresh source has nothing to say


async def test_a_booking_made_knowing_the_age_is_sent_at_its_time(sourced, monkeypatch):
    _transport(sourced.service, sourced.state, monkeypatch)  # the last look inside the HTTP client passes too
    sourced.age(40)
    ok, booked = sourced.service.schedule(fire_at=_soon(), **sourced.draft())
    assert ok, booked
    assert "30" in _told(booked)[0]
    _make_due(sourced.store, booked["operation_id"])
    await sourced.service.fire_due_operations()
    assert _row(sourced.store, booked)["state"] == "published" and len(sourced.state["calls"]) == 1


async def test_a_source_that_ages_after_the_booking_holds_the_send_until_a_person_reviews_it(sourced):
    ok, booked = sourced.service.schedule(fire_at=_soon(), **sourced.draft())
    assert ok and "notice" not in booked
    _make_due(sourced.store, booked["operation_id"])
    sourced.later(31)
    await sourced.service.fire_due_operations()
    held = _row(sourced.store, booked)
    assert held["state"] == "awaiting_approval" and held["reason"] == REASONS["source_stale"]
    assert not sourced.state["calls"]
    # The person moves it: told the age now, and it goes at the new time.
    assert sourced.service.update_schedule(held["id"], expected_version=held["version"], action="reschedule",
                                           due_at=_soon())
    assert "30" in _told(sourced.service.schedule_notice(held["id"]))[0]
    _make_due(sourced.store, held["id"])
    await sourced.service.fire_due_operations()
    assert _row(sourced.store, booked)["state"] == "published" and len(sourced.state["calls"]) == 1


@pytest.mark.parametrize("days", [0, 40])
async def test_a_source_that_changed_since_the_review_stops_everyone(sourced, days):
    sourced.age(days)
    draft, booking = sourced.draft(), sourced.draft("Harbor opens at six.")
    ok, booked = sourced.service.schedule(fire_at=_soon(), **booking)
    assert ok
    sourced.path.write_text("يغلق الميناء عند التاسعة", encoding="utf-8")
    sourced.age(days)
    ok, refused = await sourced.service.publish(**draft)
    assert not ok and refused["error"] == REASONS["source_changed"]
    ok, refused = sourced.service.schedule(fire_at=_soon(), **draft)
    assert not ok and refused["error"] == REASONS["source_changed"]
    _make_due(sourced.store, booked["operation_id"])
    await sourced.service.fire_due_operations()
    held = _row(sourced.store, booked)
    assert held["reason"] == REASONS["source_changed"] and not sourced.state["calls"]
    with pytest.raises(ValueError, match="source_changed"):
        sourced.service.update_schedule(held["id"], expected_version=held["version"], action="reschedule", due_at=_soon())


async def test_a_draft_reviewed_before_versions_were_kept_can_be_sent_and_says_so(sourced):
    ok, sent = await sourced.service.publish(**sourced.draft(reference=sourced.old_reference()))
    assert ok, sent
    assert "not recorded" in _told(sent)[0] and "لم يُسجَّل" in _told(sent)[1]
    ok, booked = sourced.service.schedule(
        fire_at=_soon(), **sourced.draft("Harbor opens at six.", reference=sourced.old_reference()))
    assert ok and "not recorded" in _told(booked)[0]
    _make_due(sourced.store, booked["operation_id"])
    await sourced.service.fire_due_operations()
    assert _row(sourced.store, booked)["state"] == "published" and len(sourced.state["calls"]) == 2


async def test_a_damaged_source_record_is_not_taken_for_an_old_one(sourced):
    ok, refused = await sourced.service.publish(
        **sourced.draft(reference={**sourced.old_reference(), "content_hash": "a" * 64}))
    assert not ok and "lacks a source version" in refused["error"] and not sourced.state["calls"]


def test_a_request_no_person_is_behind_is_still_refused(sourced):
    from kazma_core.x_api.publication_store import PublicationPolicyError

    sourced.age(40)
    for draft, reason in ((sourced.draft("Aged."), "source_stale"),
                          (sourced.draft("Old.", reference=sourced.old_reference()), "source_unrecorded")):
        with pytest.raises(PublicationPolicyError) as held:  # nobody said a person is asking
            sourced.service._reserve(sourced.state["cfg"], reply_to_id="", due_at=_soon(), origin="schedule", **draft)
        assert str(held.value) == REASONS[reason]
    assert not sourced.state["calls"] and not sourced.store.list_operations(tenant_id="default")


def test_a_caller_cannot_say_a_person_was_told(sourced):
    from kazma_core.x_api.publication_store import PublicationPolicyError

    sourced.age(40)
    draft = sourced.draft()
    draft["metadata"]["source_review"] = {"told": {"days": 41, "limit": 30}}
    with pytest.raises(PublicationPolicyError, match="source_stale"):
        sourced.service._reserve(sourced.state["cfg"], reply_to_id="", due_at=_soon(), origin="schedule", **draft)


def test_selected_passages_and_notes_are_told_by_age_and_held_when_withdrawn(library, monkeypatch):  # noqa: F811
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api import config, editorial, references
    from kazma_core.x_api.passages import browse

    db, cfg = library
    account = replace(config.get_x_config(), account_id="123")
    monkeypatch.setattr(config, "get_x_config", lambda: account)
    from datetime import date, timedelta

    through = (date.today() + timedelta(days=300)).isoformat()
    change = editorial.Approval.model_validate({"account": "123", "approved": True, "notes": [_note(through=through)]})
    get_config_store().set(editorial.EDITORIAL_KEY, editorial.approve(change, 0), category="connectors")
    passage = browse(cfg, "", "hours", 0)["passages"][0]
    note = editorial.presentation("123")["notes"][0]
    for part in ({"passages": [{key: passage[key] for key in ("chunk", "library", "digest")}]},
                 {"editorial": [{"id": note["id"], "digest": note["digest"]}]}):
        basis = {"manifest": references._manifest([]), "subject": "", "revision": 0, **part}
        assert not references.attended_review_hold(basis) and "told" not in basis
        at = _soon(45 * 86400)
        assert references.source_review_hold(basis, due_at=at) == REASONS["source_stale"]
        assert not references.attended_review_hold(basis, due_at=at)
        assert basis["told"]["days"] >= 45 and not references.source_review_hold(basis, due_at=at)
        # Past the last day a person approved, the note still holds for everyone.
        if "editorial" in part:
            assert references.attended_review_hold(basis, due_at=_soon(310 * 86400)) == REASONS["source_access"]
    assert db.archive_library("hours")
    basis = {"manifest": references._manifest([]), "subject": "", "revision": 0,
             "passages": [{key: passage[key] for key in ("chunk", "library", "digest")}]}
    assert references.attended_review_hold(basis) == REASONS["source_access"]


# ── Who could see it ─────────────────────────────────────────────────────────


def _transport(service, state, monkeypatch):
    """The real client, with its transport answering as X does."""
    from kazma_core.x_api.client import XClient

    async def receive(request):
        state["calls"].append(request.method)
        return httpx.Response(201, json={"data": {"id": str(900 + len(state["calls"]))}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _ASYNC_CLIENT(transport=httpx.MockTransport(receive)))
    monkeypatch.setattr(service, "_client", lambda cfg: XClient(cfg.credentials))


@pytest.mark.parametrize("verified_as", ["public", "protected"])
async def test_a_booking_made_before_the_audience_was_verified_is_sent(env, monkeypatch, verified_as):  # noqa: F811
    service, store, _, _, state = env
    _transport(service, state, monkeypatch)
    ok, booked = service.schedule(text="Harbor note", fire_at=_soon(), metadata={"expected_audience": "unknown"})
    assert ok
    # One kept with the word in it, as bookings were until now.
    ok, kept = service.schedule(text="Kept note", fire_at=_soon())
    with store._connection(transaction=True) as conn:
        conn.execute("UPDATE x_operations SET metadata = json_set(metadata, '$.expected_audience', 'unknown') WHERE id = ?",
                     (kept["operation_id"],))
    state["cfg"] = replace(state["cfg"], audience=verified_as)
    assert service.update_schedule(kept["operation_id"], expected_version=kept["version"], action="reschedule", due_at=_soon())
    for result in (booked, kept):
        _make_due(store, result["operation_id"])
    await service.fire_due_operations()
    assert [_row(store, result)["state"] for result in (booked, kept)] == ["published", "published"]
    assert state["calls"] == ["POST", "POST"]
    assert "expected_audience" not in json.loads(_row(store, booked)["metadata"])


@pytest.mark.parametrize("reviewed,now", [("protected", "public"), ("public", "protected"), ("protected", "unknown")])
async def test_a_real_change_of_audience_still_holds(env, monkeypatch, reviewed, now):  # noqa: F811
    from kazma_core.x_api import governance
    from kazma_core.x_api.operation_context import operation_scope

    service, store, _, _, state = env
    _transport(service, state, monkeypatch)
    state["cfg"] = replace(state["cfg"], audience=reviewed)
    ok, booked = service.schedule(text="Harbor note", fire_at=_soon(), metadata={"expected_audience": reviewed})
    assert ok
    ident = booked["operation_id"]
    state["cfg"] = replace(state["cfg"], audience=now)
    with pytest.raises(ValueError, match="x.audience"):
        service.update_schedule(ident, expected_version=booked["version"], action="reschedule", due_at=_soon())
    _make_due(store, ident)
    await service.fire_due_operations()
    assert _row(store, booked)["reason"] == REASONS["audience"] and not state["calls"]
    # The last look inside the HTTP client answers the same.
    with store._connection(transaction=True) as conn:
        conn.execute("UPDATE x_operations SET state = 'sending', lease_until = ? WHERE id = ?", (_soon(), ident))
    with operation_scope(ident):
        assert governance.transport_hold(signed_revision=_row(store, booked)["credential_revision"]) == REASONS["audience"]
