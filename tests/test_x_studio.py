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
