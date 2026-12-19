"""X as the reply tests see it: one faked network seam under the real client.

``FakeX`` answers ``XClient._request``, so the real client, poll, retry and
approve, the reply and publication stores and every gate between them run.
Nothing reaches X or a model.
"""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit

from kazma_core.x_api import mentions_fire
from kazma_core.x_api import reply as reply_mod
from kazma_core.x_api.client import XApiError, XClient
from kazma_core.x_api.config import XConfig, XCredentials
from kazma_core.x_api.consent import _recipient_key
from kazma_core.x_api.reply_store import reset_reply_store
from kazma_core.x_api.stance import MODE_DRAFT, SUMMON_ANYONE, ReplyConfig

ACCOUNT, SAM, LEE = "101", "202", "303"
NAMES = {SAM: "sam", LEE: "lee", ACCOUNT: "KazmaAI", "404": "noor"}
#: How many people follow each of them, as X says it.
FOLLOWERS = 5000
#: An hour ago, in X's own milliseconds.
_HOUR_AGO_MS = int(time.time() * 1000) - 3_600_000 - mentions_fire._TWITTER_EPOCH_MS
DAY = 86400


def at(second: float, order: int = 0) -> str:
    """The id X would give a post written *second* seconds after an hour ago."""
    return str((int(_HOUR_AGO_MS + second * 1000) << 22) + order)


class FakeX:
    """X's side: the mentions it holds, newest first and in pages, and what was posted."""

    def __init__(self) -> None:
        self.mentions: list[dict] = []
        self.posted: list[dict] = []
        self.pages: list[dict[str, str]] = []
        self.lookups: list[str] = []
        self.readable = True
        self.page_size = 100
        #: How X takes the next posts: an error each, then it accepts them.
        self.takes: list[XApiError] = []

    def say(self, ident: str, text: str, author: str = SAM, **fields) -> str:
        self.mentions.append({"id": ident, "text": text, "author_id": author, **fields})
        return ident

    def _page(self, query: dict[str, str]) -> dict:
        size = int(query["max_results"])
        if size > self.page_size:
            raise XApiError("max_results is not accepted", status=400)
        self.pages.append(query)

        def second(post):
            return mentions_fire._snowflake_start_time(post["id"])

        held = [post for post in sorted(self.mentions, key=lambda p: int(p["id"]), reverse=True)
                if query.get("start_time", "") <= second(post) <= query.get("end_time", "9999")]
        start = int(query.get("pagination_token", "0"))
        page = held[start:start + size]
        meta = {"result_count": len(page)}
        if start + size < len(held):
            meta["next_token"] = str(start + size)
        users = [{"id": ident, "username": name, "public_metrics": {"followers_count": FOLLOWERS}}
                 for ident, name in NAMES.items()]
        return {"data": page, "includes": {"users": users}, "meta": meta}

    async def request(self, _client, method, path, *, json_body=None, **_kw):
        url = urlsplit(path)
        if method == "POST" and url.path == "/2/tweets":
            if self.takes:
                raise self.takes.pop(0)
            self.posted.append(json_body)
            return {"data": {"id": str(9000 + len(self.posted))}}
        assert method == "GET", (method, path)
        if url.path == "/2/users/me":
            return {"data": {"id": ACCOUNT, "username": "KazmaAI"}}
        if url.path.endswith("/mentions"):
            return self._page({key: values[-1] for key, values in parse_qs(url.query).items()})
        if url.path.startswith("/2/tweets/"):
            ident = url.path.rsplit("/", 1)[-1]
            self.lookups.append(ident)
            found = next((post for post in self.mentions if post["id"] == ident), None)
            if found is None or not self.readable:
                raise XApiError("not allowed", status=403)
            return {"data": found, "includes": {"users": [{"id": found["author_id"], "username": NAMES[found["author_id"]],
                                                           "public_metrics": {"followers_count": FOLLOWERS}}]}}
        raise XApiError("not part of this plan", status=403)


def x_world(tmp_path, monkeypatch):
    """The body of a test module's ``x`` fixture: an account, its stores and a faked X."""
    from kazma_core.x_api import config, stance

    fake = FakeX()

    async def request(client, method, path, **kwargs):
        return await fake.request(client, method, path, **kwargs)

    async def draft(**_kwargs):
        if fake.drafting_fails:
            raise reply_mod.DraftFailed("the model is down")
        return f"The release notes list every change. ({tmp_path.name})"  # one text is posted once

    async def no_model(*_a, **_k):
        raise AssertionError("no model is asked here")

    fake.real_draft, screen = reply_mod.draft_reply, reply_mod.screen_draft
    fake.drafting_fails = fake.screen_holds = False
    fake.store = reset_reply_store(tmp_path / "x_replies.db")
    fake.account = XConfig(
        enabled=True, credentials=XCredentials("k", "s", "t", "ts"), handle="@KazmaAI", account_id=ACCOUNT,
        verified_username="KazmaAI", max_posts_per_day=9, max_posts_per_month=90, max_mentions=2, max_cashtags=1,
        max_hashtags=4, max_chars=280, duplicate_window_days=1, kill_switch=False)
    fake.cfg = ReplyConfig(
        enabled=True, mode=MODE_DRAFT, summoners=(), summoner_policy=SUMMON_ANYONE, trigger="",
        max_replies_per_day=9, max_replies_per_target_per_day=9, cooldown_per_thread_s=0,
        min_target_followers=0, poll_interval_s=600, subjects=())
    monkeypatch.setattr(XClient, "_request", request)
    monkeypatch.setattr(config, "get_x_config", lambda: fake.account)
    monkeypatch.setattr(stance, "get_reply_config", lambda: fake.cfg)
    monkeypatch.setattr(stance, "_llm_pick", no_model)
    monkeypatch.setattr(reply_mod, "draft_reply", draft)
    monkeypatch.setattr(reply_mod, "screen_draft", lambda *args, **kwargs: (
        "held by the screen" if fake.screen_holds else screen(*args, **kwargs)))
    monkeypatch.setattr(mentions_fire, "_identity", None)
    monkeypatch.setattr(mentions_fire, "_identity_key", "")
    yield fake
    reset_reply_store(tmp_path / "after.db")


async def poll(x, **kwargs):
    return await mentions_fire.poll_once(cfg=x.cfg, **kwargs)


async def approve(x, ident):
    return await reply_mod.approve_summon(ident, approval_token=x.store.get(ident).approval_token)


def suppressed(x, author: str = SAM) -> bool:
    return x.store.is_suppressed(_recipient_key(ACCOUNT, author))
