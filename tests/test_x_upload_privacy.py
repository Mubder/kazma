"""Media transfers are not copied into the X audit trail."""

from __future__ import annotations

import json

import httpx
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


class _X:
    """X's answers to an upload, by step: a status, or the error its connection raises."""

    def __init__(self, monkeypatch):
        import httpx

        self.steps, self.answers = [], {}
        real = httpx.AsyncClient

        async def receive(request):
            step = request.url.path.rsplit("/", 1)[-1]
            self.steps.append(step)
            answer = self.answers.get(step, 200)
            if isinstance(answer, Exception):
                raise answer
            if step == "metadata":
                self.said = json.loads(request.content)["metadata"]["alt_text"]["text"]
            return httpx.Response(answer, json={"data": {"id": "5150", "expires_after_secs": 80000}} if answer == 200
                                  else {"detail": "refused"})

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(receive)))


WHOLE = ["initialize", "append", "finalize", "metadata"]


@pytest.mark.parametrize("answer,released", [
    (httpx.ConnectError("refused"), True), (httpx.ConnectTimeout("slow"), True), (429, True), (403, True),
    (httpx.ReadTimeout("lost"), False), (httpx.ReadError("cut"), False), (503, False),
], ids=["refused", "unreached", "rate", "denied", "lost", "cut", "broken"])
async def test_a_first_step_that_left_nothing_on_x_does_not_lock_the_picture(account, monkeypatch, answer, released):
    from kazma_core.x_api.media_receipts import attachment_hold, upload

    x = _X(monkeypatch)
    options = dict(media_type="image/png", category="tweet_image", alt_text="A boat")
    x.answers["initialize"] = answer
    with pytest.raises(client.XApiError) as failed:
        await upload(account[0], b"boat", **options)
    assert (failed.value.outcome == "unknown") != released
    x.answers.clear()
    if released:
        assert (await upload(account[0], b"boat", **options))["media_id"] == "5150"
        assert x.steps == ["initialize", *WHOLE] and not attachment_hold(["5150"])
    else:
        with pytest.raises(client.XApiError, match="Do not repeat"):
            await upload(account[0], b"boat", **options)
        assert x.steps == ["initialize"]


@pytest.mark.parametrize("step", WHOLE[1:])
@pytest.mark.parametrize("answer", [httpx.ConnectError("refused"), 403], ids=["unsent", "rejected"])
async def test_a_later_step_keeps_the_picture_locked(account, monkeypatch, step, answer):
    from kazma_core.x_api.media_receipts import attachment_hold, upload

    x = _X(monkeypatch)
    x.answers[step] = answer
    options = dict(media_type="image/png", category="tweet_image", alt_text="A boat")
    for _ in range(2):  # X has had some of the file: it is not sent again
        with pytest.raises(client.XApiError, match="Do not repeat"):
            await upload(account[0], b"boat", **options)
    assert x.steps == WHOLE[:WHOLE.index(step) + 1] and attachment_hold(["5150"])


async def test_a_wrong_description_is_corrected_without_sending_the_picture_again(account, monkeypatch):
    from kazma_core.x_api.media_receipts import attachment_hold, upload

    x = _X(monkeypatch)
    cfg, options = account[0], dict(media_type="image/png", category="tweet_image")
    first = await upload(cfg, b"boat", **options, alt_text="A car")
    fixed = await upload(cfg, b"boat", **options, alt_text="قارب في الميناء")
    assert fixed["media_id"] == first["media_id"] and fixed["expires_at"] == first["expires_at"]
    assert x.steps == [*WHOLE, "metadata"] and x.said == "قارب في الميناء" and not attachment_hold(["5150"])
    assert (await upload(cfg, b"boat", **options, alt_text="قارب في الميناء"))["replayed"]
    assert len(x.steps) == 5
    # X refused a change, or it never left: the words X holds are the old ones, and posts may use them.
    for answer in (403, httpx.ConnectError("refused")):
        x.answers["metadata"] = answer
        with pytest.raises(client.XApiError) as refused:
            await upload(cfg, b"boat", **options, alt_text="A ship")
        assert refused.value.outcome in ("rejected", "not_sent") and not attachment_hold(["5150"])
    assert (await upload(cfg, b"boat", **options, alt_text="قارب في الميناء"))["replayed"]


async def test_a_description_x_never_confirmed_holds_the_posts_until_it_is_set_again(account, monkeypatch):
    from kazma_core.x_api.media_receipts import DescriptionUnconfirmed, attachment_hold, upload

    x = _X(monkeypatch)
    cfg, options = account[0], dict(media_type="image/png", category="tweet_image")
    await upload(cfg, b"boat", **options, alt_text="A car")
    x.answers["metadata"] = httpx.ReadTimeout("lost")
    with pytest.raises(DescriptionUnconfirmed):
        await upload(cfg, b"boat", **options, alt_text="A boat")
    assert attachment_hold(["5150"])  # which words X holds is not known
    x.answers["metadata"] = 403
    with pytest.raises(client.XApiError):
        await upload(cfg, b"boat", **options, alt_text="A boat")
    assert attachment_hold(["5150"])
    x.answers.clear()
    assert (await upload(cfg, b"boat", **options, alt_text="A boat"))["media_id"] == "5150"
    assert x.said == "A boat" and not attachment_hold(["5150"]) and x.steps.count("append") == 1


@pytest.mark.parametrize("answers,before,code,again", [
    ({"initialize": httpx.ConnectError("refused")}, "", "not_uploaded", True),
    ({"initialize": httpx.ReadTimeout("lost")}, "", "unknown", False),
    ({"metadata": httpx.ReadTimeout("lost")}, "A car", "description_unknown", True),
    ({"metadata": 403}, "A car", "rejected", False),
], ids=["nothing", "lost", "description", "refused"])
async def test_the_page_is_told_whether_it_may_try_again(account, monkeypatch, answers, before, code, again):
    import base64

    from kazma_core.x_api.media_receipts import upload
    from kazma_ui import x_api

    async def own_click():
        return None

    monkeypatch.setattr(x_api, "_own_click_refused", own_click)
    monkeypatch.setattr(x_api, "_decode_image", lambda encoded: (b"boat", "image/png"))
    x = _X(monkeypatch)
    if before:
        await upload(account[0], b"boat", media_type="image/png", category="tweet_image", alt_text=before)
    x.answers.update(answers)
    body = x_api._XMediaBody(expected_account_id="121", encoded=base64.b64encode(b"boat").decode(), alt_text="A boat")
    answer = json.loads((await x_api.x_upload_image(body)).body)
    assert (answer["code"], answer["retry_allowed"]) == (code, again)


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
