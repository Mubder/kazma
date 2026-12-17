"""Check on X settles an operation whose answer was lost (2026-10-29).

Live 2026-10-28: a metrics post timed out after X had published it, and its
delete timed out after X had deleted it. Both stayed ``outcome_unknown``:
only a recorded X answer settled an operation, a timeout leaves none, and the
unknown post kept its text from ever being posted again. X Studio's
"Check on X" (``publication_service.check_on_x``) asks X and settles it.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest

from kazma_core.x_api.publication_store import PublicationPolicyError, _PublicationStore

ACCOUNT = "2064330455885791232"
TEXT = "Kazma metrics · 2026-10-28 · tests & gates https://github.com/KazmaAI/kazma"
# A post id X made 3 s after the request below (see _post_id).
_SENT = 1793208281.0
_ASYNC_CLIENT = httpx.AsyncClient


def _post_id(epoch: float) -> str:
    return str((int(epoch * 1000) - 1288834974657) << 22)


@pytest.fixture
def store(tmp_path, monkeypatch):
    from kazma_core.x_api import publication_service, publication_store

    s = _PublicationStore(tmp_path / "publications.db")
    publication_store._set_publication_store_for_tests(s)
    monkeypatch.setattr(publication_service, "_config",
                        lambda: SimpleNamespace(account_id=ACCOUNT, credentials=None))
    monkeypatch.setattr(publication_service, "_project_pending", lambda: {"repaired": 0, "failed": []})
    yield s
    publication_store._set_publication_store_for_tests(None)


def _unknown(store, *, kind="post", text=TEXT, target="", key="k1", metadata=None):
    """An operation sent, whose answer never came back."""
    row = store.reserve(tenant_id="default", account_id=ACCOUNT, credential_revision="keys", idempotency_key=key,
                        text=text, reply_to_id=target, due_at=time.time(), max_day=50, max_month=500,
                        duplicate_days=30, origin="delete" if kind == "delete" else "immediate", kind=kind,
                        metadata=metadata)
    store.claim(row["id"], owner="o", tenant_id="default", account_id=ACCOUNT, credential_revision="keys")
    assert store.fail(row["id"], owner="o", outcome="unknown", reason="X API timed out after the request was sent")
    with store._connection(transaction=True) as conn:
        conn.execute("UPDATE x_operations SET sent_at = ? WHERE id = ?", (_SENT, row["id"]))
    return store.get(row["id"], tenant_id="default")


class _X:
    """What X shows: posts on the timeline, and posts that exist."""

    def __init__(self, *, timeline=(), existing=(), error=None):
        self.timeline, self.existing, self.error = list(timeline), set(existing), error
        self.windows = []

    async def lookup_post(self, tweet_id):
        if self.error:
            raise self.error
        return {"id": tweet_id} if tweet_id in self.existing else None

    async def own_posts(self, user_id, *, start, end):
        if self.error:
            raise self.error
        self.windows.append((user_id, start, end))
        return self.timeline


def _x(monkeypatch, fake):
    from kazma_core.x_api import publication_service

    monkeypatch.setattr(publication_service, "_client", lambda cfg: fake)


@pytest.mark.asyncio
async def test_a_delete_x_no_longer_shows_is_done(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    target = _post_id(_SENT + 3)
    op = _unknown(store, kind="delete", text="", target=target)
    _x(monkeypatch, _X(existing=()))
    result = await check_on_x(op["id"], expected_version=op["version"])
    row = store.get(op["id"], tenant_id="default")
    assert result["ok"] and result["found"]
    assert (row["state"], row["outcome"], row["tweet_id"]) == ("published", "confirmed", target)
    assert "the post is gone" in row["reason"]


@pytest.mark.asyncio
async def test_a_delete_x_still_shows_can_be_sent_again(store, monkeypatch):
    from kazma_core.x_api import publication_service
    from kazma_core.x_api.publication_service import check_on_x

    target = _post_id(_SENT + 3)
    op = _unknown(store, kind="delete", text="", target=target, key="delete:" + target)
    _x(monkeypatch, _X(existing={target}))
    result = await check_on_x(op["id"])
    row = store.get(op["id"], tenant_id="default")
    assert result["ok"] and not result["found"]
    assert (row["state"], row["outcome"]) == ("failed_permanent", "not_sent")
    assert "Delete it again" in row["reason"]

    # The delete asked again is a NEW operation, not a replay of the ended one.
    sent = []

    async def dispatch(ident, *, cfg=None):
        sent.append(ident)
        return True, {"operation_id": ident}

    monkeypatch.setattr(publication_service, "_dispatch_operation", dispatch)
    monkeypatch.setattr(publication_service, "_backfill", lambda cfg: None)
    monkeypatch.setattr(publication_service, "_limits",
                        lambda cfg: {"max_day": 50, "max_month": 500, "duplicate_days": 30})
    monkeypatch.setattr(publication_service, "credential_revision", lambda creds: "keys")
    monkeypatch.setattr("kazma_core.x_api.policy.evaluate_delete",
                        lambda cfg=None: SimpleNamespace(allow=True, reason=""))
    ok, _ = await publication_service.delete(tweet_id=target)
    assert ok and sent and sent[0] != op["id"]
    assert store.get(sent[0], tenant_id="default")["state"] == "scheduled"


@pytest.mark.asyncio
async def test_a_post_x_shows_requires_review_before_linking_its_id(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store)
    made = _post_id(_SENT + 3)
    # X's own spelling: the link as t.co, "&" escaped.
    shown = {"id": made, "text": TEXT.replace("&", "&amp;").replace("https://github.com/KazmaAI/kazma", "https://t.co/abc"),
             "entities": {"urls": [{"url": "https://t.co/abc", "expanded_url": "https://github.com/KazmaAI/kazma"}]}}
    other = {"id": _post_id(_SENT + 9), "text": "Something else"}
    fake = _X(timeline=[other, shown])
    _x(monkeypatch, fake)
    result = await check_on_x(op["id"])
    assert result["code"] == "review_match" and result["candidate_id"] == made
    assert store.get(op["id"], tenant_id="default")["state"] == "outcome_unknown"
    assert (await check_on_x(op["id"], expected_version=op["version"], candidate_id=other["id"]))["code"] == "conflict"
    result = await check_on_x(op["id"], expected_version=op["version"], candidate_id=made)
    row = store.get(op["id"], tenant_id="default")
    assert result["ok"] and result["found"]
    assert (row["state"], row["tweet_id"]) == ("published", made)
    assert abs(row["published_at"] - (_SENT + 3)) < 1
    _, start, end = fake.windows[0]
    assert start < _SENT < end


@pytest.mark.asyncio
async def test_an_absent_post_stays_unknown_and_reserved_even_after_a_nearby_delete(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store)
    deleted = _unknown(store, kind="delete", text="", target=_post_id(_SENT + 3), key="d1")
    # Negative control: while unknown, the same text cannot be posted again.
    with pytest.raises(PublicationPolicyError, match="Duplicate"):
        store.reserve(tenant_id="default", account_id=ACCOUNT, credential_revision="keys", idempotency_key="again",
                      text=TEXT, reply_to_id="", due_at=time.time(), max_day=50, max_month=500,
                      duplicate_days=30, origin="immediate")
    _x(monkeypatch, _X(timeline=[{"id": _post_id(_SENT + 9), "text": "Something else"}]))
    result = await check_on_x(op["id"])
    row = store.get(op["id"], tenant_id="default")
    assert result["code"] == "inconclusive" and not result["ok"]
    assert (row["state"], row["version"]) == ("outcome_unknown", op["version"])
    assert f"post {deleted['reply_to_id']}, made 3 s after this request" in result["error"]
    with pytest.raises(PublicationPolicyError, match="Duplicate"):
        store.reserve(tenant_id="default", account_id=ACCOUNT, credential_revision="keys", idempotency_key="again",
                      text=TEXT, reply_to_id="", due_at=time.time(), max_day=50, max_month=500,
                      duplicate_days=30, origin="immediate")


@pytest.mark.asyncio
async def test_anything_x_does_not_answer_plainly_changes_nothing(store, monkeypatch):
    from kazma_core.x_api.client import XApiError
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store)
    _x(monkeypatch, _X(error=XApiError("X API timed out (no answer in 20 s).", outcome="unknown")))
    result = await check_on_x(op["id"])
    assert result["code"] == "x_error"
    _x(monkeypatch, _X(timeline=[{"id": _post_id(_SENT + 3), "text": TEXT}, {"id": _post_id(_SENT + 5), "text": TEXT}]))
    assert (await check_on_x(op["id"]))["code"] == "ambiguous"
    assert (await check_on_x(op["id"], expected_version=op["version"] - 1))["code"] == "conflict"
    row = store.get(op["id"], tenant_id="default")
    assert (row["state"], row["version"]) == ("outcome_unknown", op["version"])


@pytest.mark.asyncio
async def test_a_reply_matches_its_parent_and_the_handles_x_adds(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    parent = _post_id(_SENT - 600)
    op = _unknown(store, text="Thanks, fixed now.", target=parent)
    elsewhere = {"id": _post_id(_SENT + 2), "text": "@someone Thanks, fixed now.",
                 "referenced_tweets": [{"type": "replied_to", "id": _post_id(_SENT - 50)}]}
    mine = {"id": _post_id(_SENT + 3), "text": "@someone Thanks, fixed now.",
            "referenced_tweets": [{"type": "replied_to", "id": parent}]}
    _x(monkeypatch, _X(timeline=[elsewhere, mine]))
    result = await check_on_x(op["id"])
    assert result["candidate_id"] == mine["id"]
    await check_on_x(op["id"], expected_version=op["version"], candidate_id=mine["id"])
    assert store.get(op["id"], tenant_id="default")["tweet_id"] == mine["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata,wrong,right", [
    ({"quote_tweet_id": "81"}, {"referenced_tweets": [{"type": "quoted", "id": "82"}]},
     {"referenced_tweets": [{"type": "quoted", "id": "81"}]}),
    ({"media_ids": ["86", "87"]}, {"attachments": {"media_keys": ["3_87", "3_86"]}},
     {"attachments": {"media_keys": ["3_86", "3_87"]}}),
    ({}, {"referenced_tweets": [{"type": "replied_to", "id": "82"}]}, {}),
    ({}, {"attachments": {"media_keys": ["3_87"]}}, {}),
])
async def test_only_the_same_destination_and_attachments_can_be_linked(store, monkeypatch, metadata, wrong, right):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store, metadata=metadata)
    candidate = {"id": _post_id(_SENT + 1), "text": TEXT}
    fake = _X(timeline=[{**candidate, **right}])
    _x(monkeypatch, fake)
    assert (await check_on_x(op["id"]))["candidate_id"] == candidate["id"]
    fake.timeline = [{**candidate, **wrong}]
    result = await check_on_x(op["id"], expected_version=op["version"], candidate_id=candidate["id"])
    assert not result["ok"]
    assert store.get(op["id"], tenant_id="default")["state"] == "outcome_unknown"


PHOTO = {"media_ids": ["86"]}
PHOTO_LINK = "https://x.com/kazma/status/1/photo/1"


def _photo_post(text, *links, parent=""):
    """X's view of a post with the picture: its words, then the link X adds for it."""
    return {"id": _post_id(_SENT + 1), "text": text, "attachments": {"media_keys": ["3_86"]},
            "entities": {"urls": [{"url": short, "expanded_url": full} for short, full in links]},
            **({"referenced_tweets": [{"type": "replied_to", "id": parent}]} if parent else {})}


@pytest.mark.asyncio
@pytest.mark.parametrize("words,shown", [
    ("Harbor at dawn", _photo_post("Harbor at dawn https://t.co/pic", ("https://t.co/pic", PHOTO_LINK))),
    ("الميناء عند الفجر", _photo_post("الميناء عند الفجر https://t.co/pic")),
    ("Hours https://example.com/a", _photo_post("Hours https://t.co/one https://t.co/pic",
     ("https://t.co/one", "https://example.com/a"), ("https://t.co/pic", PHOTO_LINK))),
    ("Harbor at dawn", _photo_post("Harbor at dawn")),
], ids=["photo", "no-entities", "own-link-too", "no-link"])
async def test_a_photo_post_whose_answer_was_lost_can_be_settled(store, monkeypatch, words, shown):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store, text=words, metadata=PHOTO)
    _x(monkeypatch, _X(timeline=[shown]))
    assert (await check_on_x(op["id"]))["candidate_id"] == shown["id"]
    result = await check_on_x(op["id"], expected_version=op["version"], candidate_id=shown["id"])
    assert result["ok"] and store.get(op["id"], tenant_id="default")["state"] == "published"


@pytest.mark.asyncio
async def test_a_photo_reply_matches_under_the_handles_x_adds(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    parent = _post_id(_SENT - 600)
    op = _unknown(store, text="Here it is.", target=parent, metadata=PHOTO)
    shown = _photo_post("@someone Here it is. https://t.co/pic", ("https://t.co/pic", PHOTO_LINK), parent=parent)
    _x(monkeypatch, _X(timeline=[shown]))
    assert (await check_on_x(op["id"]))["candidate_id"] == shown["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("words,metadata,shown", [
    ("Harbor at dawn", PHOTO, _photo_post("Harbor at dusk https://t.co/pic", ("https://t.co/pic", PHOTO_LINK))),
    ("Harbor at dawn", PHOTO, _photo_post("Harbor at dawn https://t.co/own", ("https://t.co/own", "https://example.com/a"))),
    ("Harbor at dawn", PHOTO, _photo_post("Harbor at dawn https://t.co/own https://t.co/pic",
     ("https://t.co/own", "https://example.com/a"), ("https://t.co/pic", PHOTO_LINK))),
    ("Hours https://example.com/a", PHOTO, _photo_post("Hours https://t.co/own https://t.co/pic",
     ("https://t.co/own", "https://example.com/b"), ("https://t.co/pic", PHOTO_LINK))),
    ("Hours https://example.com/a", PHOTO, _photo_post("Hours https://t.co/pic", ("https://t.co/pic", PHOTO_LINK))),
    ("Harbor at dawn", PHOTO, _photo_post("Harbor at dawn https://t.co/pic and more", ("https://t.co/pic", PHOTO_LINK))),
    ("Harbor at dawn", {}, {"id": _post_id(_SENT + 1), "text": "Harbor at dawn https://t.co/pic"}),
], ids=["other-words", "own-link-last", "own-link-before", "other-own-link", "own-link-missing", "link-inside", "no-media"])
async def test_posts_that_differ_in_their_own_words_never_match(store, monkeypatch, words, metadata, shown):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store, text=words, metadata=metadata)
    _x(monkeypatch, _X(timeline=[shown]))
    result = await check_on_x(op["id"])
    assert result["code"] == "inconclusive"
    assert store.get(op["id"], tenant_id="default")["state"] == "outcome_unknown"


@pytest.mark.asyncio
async def test_repost_recovery_uses_the_source_id_and_a_fresh_review(store, monkeypatch):
    from kazma_core.x_api.publication_service import check_on_x

    op = _unknown(store, kind="repost", target="123", text="Repost of 123")
    candidate = {"id": _post_id(_SENT + 1), "text": "RT @a text",
                 "referenced_tweets": [{"type": "retweeted", "id": "123"}]}
    _x(monkeypatch, _X(timeline=[candidate]))
    assert (await check_on_x(op["id"]))["candidate_id"] == candidate["id"]
    result = await check_on_x(op["id"], expected_version=op["version"], candidate_id=candidate["id"])
    assert result["ok"] and result["tweet_id"] == "123"


# ── The client's two reads, against X's own answers ─────────────────────────

def _client_answering(monkeypatch, answer):
    from kazma_core.x_api import ai_budget
    from kazma_core.x_api.client import XClient
    from kazma_core.x_api.config import XCredentials

    original, seen = _ASYNC_CLIENT, []

    async def handle(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=answer(request))

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(ai_budget, "reserve_read", lambda *a, **k: None)
    return XClient(XCredentials("a", "b", "c", "d")), seen


@pytest.mark.asyncio
async def test_lookup_reads_xs_not_found_and_refuses_anything_else(monkeypatch):
    from kazma_core.x_api.client import XApiError

    gone = {"errors": [{"value": "123", "detail": "Could not find tweet with ids: [123].", "title": "Not Found Error",
                        "resource_type": "tweet", "parameter": "ids", "resource_id": "123",
                        "type": "https://api.twitter.com/2/problems/resource-not-found"}]}
    client, _ = _client_answering(monkeypatch, lambda r: gone)
    assert await client.lookup_post("123") is None
    client, _ = _client_answering(monkeypatch, lambda r: {"data": [{"id": "123", "author_id": ACCOUNT}]})
    assert (await client.lookup_post("123"))["id"] == "123"
    hidden = {"errors": [{"value": "123", "type": "https://api.twitter.com/2/problems/not-authorized-for-resource"}]}
    client, _ = _client_answering(monkeypatch, lambda r: hidden)
    with pytest.raises(XApiError):
        await client.lookup_post("123")


@pytest.mark.asyncio
async def test_own_posts_reads_every_page_of_the_window(monkeypatch):
    def answer(request):
        if "pagination_token" in str(request.url):
            return {"data": [{"id": "2", "text": "b"}], "meta": {}}
        return {"data": [{"id": "1", "text": "a"}], "meta": {"next_token": "t1"}}

    client, seen = _client_answering(monkeypatch, answer)
    posts = await client.own_posts(ACCOUNT, start=_SENT - 120, end=_SENT + 900)
    assert [p["id"] for p in posts] == ["1", "2"]
    assert f"/2/users/{ACCOUNT}/tweets?" in seen[0] and "start_time=" in seen[0] and "end_time=" in seen[0]
    assert "attachments" in seen[0]


@pytest.mark.asyncio
async def test_partial_timeline_cannot_establish_a_unique_match(monkeypatch):
    from kazma_core.x_api.client import XApiError

    client, _ = _client_answering(monkeypatch, lambda _: {
        "data": [{"id": "1", "text": TEXT}], "meta": {}, "errors": [{"title": "partial"}],
    })
    with pytest.raises(XApiError, match="incomplete"):
        await client.own_posts(ACCOUNT, start=_SENT - 120, end=_SENT + 900)


@pytest.mark.parametrize("kind", ["post", "repost"])
def test_receipt_requires_the_complete_request(store, monkeypatch, tmp_path, kind):
    from kazma_core.x_api import audit, publication_service

    receipts = audit.XAuditLog(tmp_path / "receipt.db")
    monkeypatch.setattr(audit, "get_x_audit", lambda: receipts)
    if kind == "post":
        op = _unknown(store, metadata={"media_ids": ["56"], "quote_tweet_id": "99"})
        endpoint = "/2/tweets"
        request = {"text": TEXT, "media": {"media_ids": ["56"]}, "quote_tweet_id": "99"}
        wrong = [{"text": TEXT}, {**request, "quote_tweet_id": "77"}, {**request, "media": {"media_ids": ["77"]}}]
        answer = {"id": "111"}
    else:
        op = _unknown(store, kind="repost", target="111", text="Repost of 111")
        endpoint = f"/2/users/{ACCOUNT}/retweets"
        request, wrong, answer = {"tweet_id": "111"}, [{"tweet_id": "222"}], {"retweeted": True}
    for body in [*wrong, request]:
        receipts.log(action=kind, method="POST", endpoint=endpoint, http_status=200, operation_id=op["id"],
                     request_body=body, response_body={"data": answer})
        assert publication_service._reconcile_receipts() == int(body == request)
    assert store.get(op["id"], tenant_id="default")["tweet_id"] == "111"
