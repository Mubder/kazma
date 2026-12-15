"""Media transfers are not copied into the X audit trail."""

from __future__ import annotations

import pytest

from kazma_core.x_api import client
from kazma_core.x_api.config import XCredentials


@pytest.mark.parametrize("action,body", [
    ("media_append", {"segment_index": 3, "media": "private-data"}),
    ("media_alt_text", {"metadata": {"alt_text": {"text": "private-data"}}}),
])
async def test_no_upload_content_or_echo_in_audit(monkeypatch, action, body):
    entries = []
    monkeypatch.setattr(client, "log_x_event", lambda **kwargs: entries.append(kwargs))
    await client._audit(action=action, request_body=body, response_body={"echo": "private-data"})
    assert len(entries) == 1 and "private-data" not in str(entries)
    assert entries[0]["request_body"] == ({"segment_index": 3} if action == "media_append" else {})
    await client._audit(action="post", request_body={"text": "ordinary post"})
    assert entries[-1]["request_body"]["text"] == "ordinary post"


async def test_alt_text_cannot_be_silently_truncated_and_unknown_processing_is_held(monkeypatch):
    steps = []

    async def respond(method, path, **kwargs):
        steps.append(path)
        if path.endswith("initialize"):
            return {"data": {"id": "31", "expires_after_secs": 117}}
        if path.endswith("finalize"):
            return {"data": {"processing_info": {"state": "unrecognized"}}}
        return {}

    api = client.XClient(XCredentials("a", "b", "c", "d"))
    monkeypatch.setattr(api, "_request", respond)
    for alt in ["x" * 1001, "ص" * 1001]:
        with pytest.raises(client.XApiError, match="Shorten"):
            await api.upload_media(b"photo", media_type="image/png", category="tweet_image", alt_text=alt)
    assert steps == []
    with pytest.raises(client.XApiError, match="unrecognized"):
        await api.upload_media(b"photo", media_type="image/png", category="tweet_image", alt_text="وصف")
    assert len(steps) == 3


@pytest.fixture
def account(monkeypatch):
    from dataclasses import replace

    from kazma_core.x_api import config

    state = [replace(config.get_x_config(), enabled=True, account_id="121", handle="harbor", kill_switch=False,
                     credentials=XCredentials("a", "b", "c", "d"))]
    monkeypatch.setattr(config, "get_x_config", lambda: state[0])
    return state


async def test_upload_receipt_is_bound_to_account_space_bytes_description_and_expiry(account, monkeypatch):
    import time
    from dataclasses import replace

    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.media_receipts import attachment_hold, media_inventory, upload

    transfers = []

    async def send(self, data, **kwargs):
        transfers.append(data)
        return {"media_id": "991", "expires_after_secs": 900}

    monkeypatch.setattr(client.XClient, "upload_media", send)
    options = dict(media_type="image/png", category="tweet_image", alt_text="وصف الميناء")
    cfg = account[0]
    with tenant_scope("a"):
        assert attachment_hold(["991"])
        receipt = await upload(cfg, b"file data", **options)
        assert receipt["expires_at"] > time.time()
        assert (await upload(cfg, b"file data", **options))["replayed"]
        assert not attachment_hold(["991"])
        assert attachment_hold(["991"], due_at=time.time() + 880)
        assert attachment_hold(["991", "991"]) and attachment_hold(["991", "992"])
        assert "file data" not in str(media_inventory(cfg)) and "الميناء" not in str(media_inventory(cfg))
        with pytest.raises(client.XApiError):
            await upload(cfg, b"file data", **{**options, "alt_text": "different description"})
        account[0] = replace(cfg, account_id="122")
        assert attachment_hold(["991"])
        account[0] = replace(cfg, credentials=XCredentials("new", "b", "c", "d"))
        assert attachment_hold(["991"])
        account[0] = cfg
    with tenant_scope("b"):
        assert not media_inventory(cfg) and attachment_hold(["991"])
    assert transfers == [b"file data"]


@pytest.mark.parametrize("failure", ["lost", "missing_expiry", "cancelled"])
async def test_partial_transfer_never_authorizes_a_post_or_an_automatic_retry(account, monkeypatch, failure):
    import asyncio

    from kazma_core.x_api.media_receipts import attachment_hold, media_inventory, upload

    calls = []

    async def incomplete(self, data, **kwargs):
        calls.append(1)
        if failure == "cancelled":
            raise asyncio.CancelledError()
        if failure == "lost":
            raise client.XApiError("response lost", outcome="unknown")
        return {"media_id": "45"}

    monkeypatch.setattr(client.XClient, "upload_media", incomplete)
    options = dict(media_type="image/png", category="tweet_image", alt_text="A boat")
    with pytest.raises(asyncio.CancelledError if failure == "cancelled" else client.XApiError):
        await upload(account[0], b"boat", **options)
    with pytest.raises(client.XApiError, match="Do not repeat"):
        await upload(account[0], b"boat", **options)
    assert calls == [1] and attachment_hold(["45"])
    assert media_inventory(account[0])[0]["state"] == "unconfirmed"


async def test_attended_image_upload_checks_approvers_account_and_type_before_effect(account, monkeypatch):
    import base64
    import json

    from fastapi.responses import JSONResponse
    from kazma_ui import x_api

    calls = []
    refused = [JSONResponse({"ok": False}, status_code=403)]

    async def own_click():
        return refused[0]

    async def transfer(cfg, data, **kwargs):
        calls.append((cfg.account_id, data, kwargs))
        return {"media_id": "45", "expires_at": 1900000000}

    monkeypatch.setattr(x_api, "_own_click_refused", own_click)
    monkeypatch.setattr("kazma_core.x_api.media_receipts.upload", transfer)
    photo = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    body = x_api._XMediaBody(expected_account_id="121", encoded=base64.b64encode(photo).decode(), alt_text="صورة")
    assert (await x_api.x_upload_image(body)).status_code == 403
    refused[0] = None
    for key, value in [("expected_account_id", "122"), ("encoded", "****"), ("encoded", "YWFh")]:
        assert (await x_api.x_upload_image(body.model_copy(update={key: value}))).status_code in (400, 409)
    assert calls == []
    result = await x_api.x_upload_image(body)
    assert json.loads(result.body)["media_id"] == "45"
    assert calls == [("121", photo, {"category": "tweet_image", "alt_text": "صورة", "media_type": "image/png"})]
