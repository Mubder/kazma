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
