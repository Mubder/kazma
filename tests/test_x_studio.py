"""X Studio: policy preview, publish choke, drafts inbox, CSRF on post-now."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.x_api.config import XConfig, XCredentials
from kazma_core.x_api.ledger import XPostLedger

_CSRF = {"X-Requested-With": "XMLHttpRequest"}


def _cfg(**overrides) -> XConfig:
    creds = XCredentials("k", "ks", "t", "ts")
    base = dict(
        enabled=True,
        handle="@kazma",
        credentials=creds,
        max_posts_per_day=8,
        max_posts_per_month=80,
        max_mentions=2,
        max_cashtags=1,
        max_hashtags=4,
        max_chars=280,
        duplicate_window_days=30,
        kill_switch=False,
        account_id="123",
    )
    base.update(overrides)
    return XConfig(**base)


@pytest.fixture()
def studio_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import kazma_core.x_api.config as config_mod
    import kazma_core.x_api.ledger as ledger_mod
    import kazma_core.x_api.policy as policy_mod

    ledger = XPostLedger(tmp_path / "x_posts.db")
    cfg = _cfg()
    monkeypatch.setattr(config_mod, "get_x_config", lambda: cfg)
    monkeypatch.setattr(ledger_mod, "get_ledger", lambda: ledger)
    monkeypatch.setattr(policy_mod, "get_ledger", lambda: ledger)
    return {"cfg": cfg, "ledger": ledger, "tmp": tmp_path}


@pytest.fixture()
def client(studio_env):
    from kazma_ui.scheduled_api import create_scheduled_router
    from kazma_ui.x_api import protected_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    app.include_router(create_scheduled_router(None, None))
    with TestClient(app) as c:
        yield c


def test_preview_allows_short_text(client) -> None:
    resp = client.post("/api/x/preview", json={"text": "hello from kazma"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["allow"] is True
    assert data["chars"] == len("hello from kazma")


def test_preview_denies_281_chars(client) -> None:
    """Negative control: over-length must fail closed, not be grepped in source."""
    resp = client.post("/api/x/preview", json={"text": "x" * 281})
    assert resp.status_code == 200
    data = resp.json()
    assert data["allow"] is False
    assert data["chars"] == 281


def test_preview_denies_too_many_mentions(client) -> None:
    resp = client.post("/api/x/preview", json={"text": "hi @a @b @c friends"})
    assert resp.json()["allow"] is False


@pytest.mark.asyncio
async def test_publish_does_not_call_api_when_denied(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.x_api.booking import publish_x_post

    called = {"n": 0}

    class _Boom:
        async def create_tweet(self, *a, **k):
            called["n"] += 1
            raise AssertionError("must not hit X when policy denies")

    monkeypatch.setattr("kazma_core.x_api.client.XClient", lambda *a, **k: _Boom())
    ok, payload = await publish_x_post(text="x" * 281)
    assert ok is False
    assert payload["posted"] is False
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_publish_records_ledger_on_success(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.x_api.booking import publish_x_post

    class _Ok:
        async def create_tweet(self, text, reply_to_id=""):
            return {"id": "123", "text": text}

    monkeypatch.setattr("kazma_core.x_api.client.XClient", lambda *a, **k: _Ok())
    ok, payload = await publish_x_post(text="studio post")
    assert ok is True
    assert payload["tweet_id"] == "123"
    assert studio_env["ledger"].count_since(0) == 1


@pytest.mark.asyncio
async def test_publish_generic_exception_is_sanitized(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kazma_core.x_api.booking import publish_x_post

    class _Boom:
        async def create_tweet(self, *a, **k):
            raise RuntimeError("oauth_token=SECRET library traceback")

    monkeypatch.setattr("kazma_core.x_api.client.XClient", lambda *a, **k: _Boom())
    ok, payload = await publish_x_post(text="unique sanitize probe")
    assert ok is False
    err = str(payload.get("error") or "")
    assert "SECRET" not in err
    assert "traceback" not in err.lower()
    assert "X request failed" in err


@pytest.mark.parametrize("endpoint", ["/api/x/post", "/api/scheduled/x"])
def test_studio_review_binds_account_and_exact_saved_text(client, tmp_path, monkeypatch, endpoint):
    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.x_api import publication_service

    store = ArtifactStore(tmp_path / "proposals.db")
    saved = store.save_proposal("default", "thread-a", "tweets", ["نص معتمد"])
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: store)
    payload = {"text": "نص معتمد", "proposal_id": saved["items"][0]["id"], "expected_account_id": "123"}
    if endpoint.endswith("/x"):
        payload["when"] = "1h"
    attempts = []
    reserve = publication_service._reserve

    def track(cfg, **kwargs):
        attempts.append(cfg.account_id)
        return reserve(cfg, **kwargs)

    class Stub:
        async def create_tweet(self, text, reply_to_id=""):
            return {"id": "12345", "text": text}

    monkeypatch.setattr(publication_service, "_reserve", track)
    monkeypatch.setattr(publication_service, "_client", lambda cfg: Stub())
    for change in ({"expected_account_id": "456"}, {"text": "another draft"}, {"expected_audience": "protected"}):
        refused = client.post(endpoint, json={**payload, **change}, headers=_CSRF)
        assert refused.status_code in (400, 409), refused.text
        assert refused.json()["ok"] is False
        assert not attempts
    approved = client.post(endpoint, json=payload, headers=_CSRF)
    assert approved.status_code == 200, approved.text
    assert attempts == ["123"]


def test_emergency_pause_is_revision_bound_and_blocks_actual_sends(client, monkeypatch):
    from kazma_core.tenant_context import tenant_scope

    calls = []
    monkeypatch.setattr("kazma_core.x_api.publication_service._client", lambda cfg: calls.append(cfg))
    with tenant_scope("emergency"):
        body = {"expected_revision": 0, "controls": {"pause_all": True}}
        assert client.put("/api/x/governance", json=body).status_code == 403
        saved = client.put("/api/x/governance", json=body, headers=_CSRF)
        assert saved.status_code == 200, saved.text
        assert not client.get("/api/x/status").json()["can_post"]
        body["controls"]["pause_all"] = False
        assert client.put("/api/x/governance", json=body, headers=_CSRF).status_code == 409
        for url in ("/api/x/post", "/api/scheduled/x"):
            refusal = client.post(url, json={"text": "لا تنشر", "when": "1h"}, headers=_CSRF)
            assert "paused" in refusal.json()["error"]
        assert not calls
        body["expected_revision"] = 1
        assert client.put("/api/x/governance", json=body, headers=_CSRF).status_code == 200
        assert client.get("/api/x/status").json()["can_post"]


def test_schedule_and_reschedule_require_a_live_media_receipt(client, studio_env):
    from kazma_core.x_api.media_receipts import _finish, _start
    from kazma_core.x_api.publication_service import queue_inventory

    cfg = studio_env["cfg"]
    body = {"text": "Harbor photo", "expected_account_id": "123", "when": "10m", "media_ids": ["111"]}
    assert client.post("/api/scheduled/x", json=body, headers=_CSRF).status_code == 400
    claim = _start(cfg, b"fixture", "tweet_image", "Harbor")
    _finish(cfg, claim, {"media_id": "111", "expires_after_secs": 1200})
    assert client.post("/api/scheduled/x", json={**body, "when": "2h"}, headers=_CSRF).status_code == 400
    response = client.post("/api/scheduled/x", json=body, headers=_CSRF)
    assert response.status_code == 200, response.text
    row = queue_inventory()["items"][0]
    assert row["media_ids"] == ["111"]
    refused = client.post(f"/api/x/queue/{row['id']}/reschedule", headers=_CSRF,
                          json={"expected_version": row["version"], "when": "2h"})
    assert refused.status_code == 400
    assert queue_inventory()["items"][0]["version"] == row["version"]


def test_the_page_says_a_drafts_source_age_before_and_after_it_goes(client, tmp_path, monkeypatch):
    import os
    import time
    from dataclasses import replace

    from kazma_core.agent.artifacts import ArtifactStore
    from kazma_core.x_api import publication_service, references, stance

    class Stub:
        async def create_tweet(self, text, reply_to_id=""):
            return {"id": "12345", "text": text}

    path = tmp_path / "hours.md"
    path.write_text("Opens at nine.", encoding="utf-8")
    os.utime(path, (time.time() - 40 * 86400,) * 2)
    cfg = replace(stance.get_reply_config(), drafting_references=(str(path),))
    monkeypatch.setattr(stance, "get_reply_config", lambda: cfg)
    store = ArtifactStore(tmp_path / "proposals.db")
    monkeypatch.setattr("kazma_core.agent.artifacts.get_artifact_store", lambda: store)
    monkeypatch.setattr(publication_service, "_client", lambda cfg: Stub())
    review = {"references": [references.load_references((str(path),))[0].summary()]}
    texts = ["Opens at nine.", "يفتح عند التاسعة"]
    now, later = [{"text": item["text"], "proposal_id": item["id"]} for text in texts
                  for item in store.save_proposal("default", "", "x_posts", [text], reviews=[review])["items"]]

    def notice(url, body, status=200):
        answer = client.post(url, json=body, headers=_CSRF)
        assert answer.status_code == status, answer.text
        return answer.json().get("notice")

    said = notice("/api/x/preview", now)
    assert "40" in said["en"] and "40" in said["ar"]
    assert notice("/api/x/preview", {"text": now["text"]}) is None
    assert notice("/api/x/post", now) == said
    assert notice("/api/scheduled/x", {**later, "when": "1h"}) == said
    item = client.get("/api/x/queue").json()["items"][0]
    assert notice(f"/api/x/queue/{item['id']}/reschedule", {"expected_version": item["version"], "when": "3d"})["en"] != said["en"]
    path.write_text("Opens at ten.", encoding="utf-8")
    assert notice("/api/x/preview", later) is None
    item = client.get("/api/x/queue").json()["items"][0]
    assert notice(f"/api/x/queue/{item['id']}/reschedule", {"expected_version": item["version"], "when": "4d"}, 400) is None


def test_campaign_resumes_only_unbooked_slots_and_preserves_reviewed_terms(client):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.composer import load

    start = (datetime.now(timezone.utc) + timedelta(days=3)).replace(second=0, microsecond=0)
    local = start.astimezone(ZoneInfo("Asia/Kuwait"))
    slots = [{"id": str(uuid4()), "text": f"Harbor الميناء {i}",
              "when": (local + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M")} for i in range(2)]
    plan = {"id": str(uuid4()), "objective": "Show opening hours", "occasion": "Opening",
            "day": local.date().isoformat(), "zone": "Asia/Kuwait", "account": "123",
            "unit_cents": 25, "slots": slots}

    def save(revision, campaign):
        return client.put("/api/x/composer", headers=_CSRF,
                          json={"expected_revision": revision, "campaign": campaign, "text": "Unrelated draft"})

    def get():
        return client.get("/api/x/composer").json()

    def book(index, revision=1, **changes):
        review = {"id": plan["id"], "slot": slots[index]["id"], "revision": revision, "confirmed": True}
        return client.post("/api/scheduled/x", headers=_CSRF, json={
            "campaign": review, "when": (start + timedelta(hours=index)).isoformat(),
            "text": slots[index]["text"], "expected_account_id": "123", "expected_audience": "unknown", **changes})

    assert save(0, {**plan, "slots": [slots[0], slots[0]]}).status_code == 422
    assert save(0, plan).status_code == 200
    assert book(0, 2).status_code == 400
    assert book(0, when="2h").status_code == 400
    assert book(0, reply_to_id="321").status_code == 400
    assert book(0, text="Different post").status_code == 400
    assert book(0, expected_account_id="777").status_code == 400
    assert not get()["campaign_report"]
    response = book(0)
    assert response.status_code == 200, response.text
    assert get()["content"]["text"] == "Unrelated draft"
    assert not load(actor="another")["content"]
    with tenant_scope("another"):
        assert not load(actor="local-operator")["content"]
    key = slots[0]["id"]
    receipt = get()["campaign_report"][key]
    assert receipt["id"] == response.json()["operation_id"]
    assert receipt["booked"]["objective"] == plan["objective"]
    assert save(1, {**plan, "slots": slots[1:]}).status_code == 409
    assert save(1, {**plan, "unit_cents": 90}).status_code == 200
    assert book(1).status_code == 400
    assert book(1, 2).status_code == 200
    assert client.post(f"/api/x/queue/{receipt['id']}/cancel", headers=_CSRF,
                       json={"expected_version": receipt["version"]}).status_code == 200
    assert book(0, 2).status_code == 400
    report = get()["campaign_report"]
    assert report[key]["state"] == "cancelled" and report[key]["booked"]["unit_cents"] == 25
    assert report[slots[1]["id"]]["booked"]["unit_cents"] == 90
    queue = client.get("/api/x/queue?include_finished=true")
    assert queue.json()["count"] == 2
    # Everyone in the space reads the queue. The plan's goal and cost are its author's.
    assert [item["campaign"] for item in queue.json()["items"]] == [{"occasion": "Opening"}] * 2
    assert plan["objective"] not in queue.text and "unit_cents" not in queue.text


def test_post_now_csrf_required(client) -> None:
    resp = client.post("/api/x/post", json={"text": "hello"})
    assert resp.status_code == 403


def test_post_now_policy_deny_is_400(client, monkeypatch: pytest.MonkeyPatch) -> None:
    resp = client.post("/api/x/post", json={"text": "x" * 281}, headers=_CSRF)
    assert resp.status_code == 400
    assert resp.json()["posted"] is False


def test_list_proposals_returns_saved_items(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.agent.artifacts import ArtifactStore

    store = ArtifactStore(tmp_path / "artifacts.db")
    payload = store.save_proposal("default", "thread-a", "tweets", ["draft one", "draft two"])
    rows = store.list_proposals(tenant_id="default")
    texts = {r["text"] for r in rows}
    assert "draft one" in texts
    assert "draft two" in texts
    assert all(r["proposal_id"] == payload["proposal_id"] for r in rows)


def test_post_now_rewrites_to_stored_proposal(
    client, studio_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import kazma_core.agent.artifacts as art_mod
    from kazma_core.agent.artifacts import ArtifactStore

    store = ArtifactStore(tmp_path / "artifacts.db")
    saved = store.save_proposal("default", "thread-a", "tweets", ["canonical draft"])
    item_id = saved["items"][0]["id"]
    monkeypatch.setattr(art_mod, "get_artifact_store", lambda: store)

    captured: dict[str, str] = {}

    class _Ok:
        async def create_tweet(self, text, reply_to_id=""):
            captured["text"] = text
            return {"id": "99", "text": text}

    monkeypatch.setattr("kazma_core.x_api.client.XClient", lambda *a, **k: _Ok())
    resp = client.post(
        "/api/x/post",
        json={"text": "edited in the composer", "proposal_id": item_id},
        headers=_CSRF,
    )
    assert resp.status_code == 200, resp.text
    assert captured["text"] == "canonical draft"
    assert resp.json()["tweet_id"] == "99"
    remaining = store.list_proposals(tenant_id="default")
    assert remaining == []


def test_post_now_unknown_proposal_is_400(client) -> None:
    resp = client.post(
        "/api/x/post",
        json={"text": "hello", "proposal_id": "prop_missing:1"},
        headers=_CSRF,
    )
    assert resp.status_code == 400
    assert "proposal_id" in resp.json()["error"]


def test_delete_csrf_required(client) -> None:
    resp = client.post("/api/x/delete", json={"tweet_id": "1"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_delete_does_not_call_api_when_disabled(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kazma_core.x_api.booking import delete_x_post

    monkeypatch.setattr(
        "kazma_core.x_api.config.get_x_config",
        lambda: _cfg(enabled=False),
    )
    called = {"n": 0}

    class _Boom:
        async def delete_tweet(self, *a, **k):
            called["n"] += 1
            raise AssertionError("must not hit X when connector is off")

    monkeypatch.setattr("kazma_core.x_api.client.XClient", lambda *a, **k: _Boom())
    ok, payload = await delete_x_post(tweet_id="123")
    assert ok is False
    assert payload["deleted"] is False
    assert called["n"] == 0


def test_studio_page_and_sidebar_are_wired() -> None:
    root = Path(__file__).resolve().parents[1]
    from tests._sidebar_markup import rendered_sidebar

    # The sidebar is drawn from the menu's catalog (kazma_ui/nav_menu.py).
    sidebar = rendered_sidebar()
    assert 'href="/x"' in sidebar
    assert (root / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").is_file()
    assert (root / "kazma-ui" / "kazma_ui" / "static" / "js" / "x_studio.js").is_file()
    html = (root / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").read_text(encoding="utf-8")
    js = (root / "kazma-ui" / "kazma_ui" / "static" / "js" / "x_studio.js").read_text(encoding="utf-8")
    assert "x-cloak" in html
    assert "two-col-grid" in html
    assert "replyToId" in js
    assert "proposal_id" in js
    assert "reschedule" in js
    assert "/api/x/delete" in js
    assert ":dir=" in html
    assert "displayBody" in js
    assert "textDir" in js
    assert "stampAr" in js
    assert "x-effect=\"stampAr" in html
    assert "xs-body" in html
    assert "pageDir" in (
        Path(__file__).resolve().parents[1]
        / "kazma-ui" / "kazma_ui" / "static" / "js" / "bidi.js"
    ).read_text(encoding="utf-8")
    assert "unicode-bidi: plaintext" not in html
    assert "display: -webkit-box" not in html
    css = (root / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css").read_text(
        encoding="utf-8"
    )
    assert ".xs-row .txt[dir=\"rtl\"]" in css
    assert "direction: rtl !important" in css
    assert "display: block !important" in css


def test_bidi_js_pins_arabic_tweets_rtl() -> None:
    script = (
        Path(__file__).resolve().parents[1] / "tests" / "js" / "test_bidi_post_dir.js"
    )
    out = subprocess.run(
        ["node", str(script)], capture_output=True, text=True, timeout=20
    )
    assert out.returncode == 0, out.stdout + out.stderr


def test_studio_revision_and_loading_behavior() -> None:
    script = Path(__file__).resolve().parents[1] / "tests" / "js" / "test_x_studio_revisions.js"
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stdout + out.stderr


def test_every_section_a_failed_read_names_is_worded():
    """The notice fills "Could not refresh {section}" from the section's key."""
    import re

    from kazma_ui.i18n import TRANSLATIONS

    page = Path(__file__).resolve().parents[1] / "kazma-ui/kazma_ui/static/js/x_studio.js"
    sections = {*re.findall(r"_readSection\('(\w+)'", page.read_text(encoding="utf-8")), "preview"}
    assert {"status", "queue", "threads"} <= sections
    unnamed = [s for s in sorted(sections) for lang in ("en", "ar")
               if not TRANSLATIONS.get(f"x_studio.section_{s}", {}).get(lang)]
    assert not unnamed
