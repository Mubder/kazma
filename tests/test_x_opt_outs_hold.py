"""A person who asked for replies to stop gets none, whatever happened before.

X itself is faked at ``XClient._request``, so the real client, the real poll,
retry and approve, the reply store and the publication gates run. The cases:
the first draft failed, was held or was skipped, the person then said stop,
and someone pressed Retry and Approve; a stop written in Arabic as people
write it; a stop in the long part of a post; a stop among more mentions than
one poll reads; and an account's first read, which takes in every mention X
still has and answers only the fresh ones.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from kazma_core.x_api import mentions_fire
from kazma_core.x_api import reply as reply_mod
from kazma_core.x_api.client import XApiError, XClient
from kazma_core.x_api.config import XConfig, XCredentials
from kazma_core.x_api.consent import _asks_for_reply, _recipient_key, opts_out
from kazma_core.x_api.governance import REASONS
from kazma_core.x_api.reply_store import reset_reply_store
from kazma_core.x_api.stance import MODE_AUTO, MODE_DRAFT, SUMMON_ANYONE, ReplyConfig, Subject

ACCOUNT, SAM, LEE = "101", "202", "303"
NAMES = {SAM: "sam", LEE: "lee"}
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
        users = [{"id": ident, "username": name, "public_metrics": {"followers_count": 5000}}
                 for ident, name in NAMES.items()]
        return {"data": page, "includes": {"users": users}, "meta": meta}

    async def request(self, _client, method, path, *, json_body=None, **_kw):
        url = urlsplit(path)
        if method == "POST" and url.path == "/2/tweets":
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
            return {"data": found, "includes": {}}
        raise XApiError("not part of this plan", status=403)


@pytest.fixture
def x(tmp_path, monkeypatch):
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


# ── the first attempt ended without a decision ────────────────────────────

ENDED = ["the model was down", "routing held it", "the trigger was missing", "the screen refused it"]


async def _first_attempt(x, how: str) -> str:
    """A question whose first attempt ended as *how* says; what ended it is put right after."""
    usual = x.cfg
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    if how == "the model was down":
        x.drafting_fails = True
    elif how == "routing held it":
        cards = (Subject(id="a", match=("harbor",), view="Good.", target="Harbor", side="support"),
                 Subject(id="b", match=("explain",), view="Bad.", target="Harbor", side="against"))
        x.cfg = replace(usual, subjects=cards)
    elif how == "the trigger was missing":
        x.cfg = replace(usual, trigger="#ask")
    else:
        x.screen_holds = True
    rows = await poll(x)
    x.drafting_fails, x.screen_holds, x.cfg = False, False, usual
    assert [row["action"] for row in rows] in (["failed"], ["needs_review"], ["skipped"]), rows
    assert not x.store.get(asked).draft_text
    return asked


@pytest.mark.parametrize("stop", ["@KazmaAI STOP", "@KazmaAI من فضلك توقف"])
@pytest.mark.parametrize("how", ENDED)
async def test_a_stop_after_a_failed_attempt_holds_through_retry_and_approve(x, how, stop):
    asked = await _first_attempt(x, how)
    x.say(at(20), stop)
    await poll(x)
    assert suppressed(x)
    again = await reply_mod.retry_summon(asked)
    await approve(x, asked)
    assert x.posted == []
    assert again.reason == REASONS["opt_out"], again
    assert x.store.get(asked).status == "skipped"


@pytest.mark.parametrize("how", ENDED)
async def test_a_stop_between_retry_and_approve_holds_too(x, how):
    asked = await _first_attempt(x, how)
    assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
    x.say(at(20), "@KazmaAI STOP")
    await poll(x)
    refused = await approve(x, asked)
    assert x.posted == []
    assert not refused.ok and refused.reason == REASONS["opt_out"]
    assert x.lookups == []


@pytest.mark.parametrize("how", ENDED)
async def test_control_without_a_stop_the_retried_reply_is_posted(x, how):
    asked = await _first_attempt(x, how)
    x.say(at(20), "@KazmaAI STOP", author=LEE)  # somebody else's stop is theirs
    await poll(x)
    assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
    sent = await approve(x, asked)
    assert sent.ok, sent.reason
    assert [post["reply"]["in_reply_to_tweet_id"] for post in x.posted] == [asked]
    assert x.lookups == []  # who asked was stored with the mention


# ── conversations stored without the person ───────────────────────────────


async def _stored_before(x, ident: str, text: str = "@KazmaAI please explain Harbor") -> str:
    """A row as an older version left it: no author, and a draft that failed."""
    assert x.store.claim(summon_id=ident, parent_id=ident, target_handle="sam", summoner="sam",
                         parent_text=text, summon_text=text)
    x.store.mark_failed(ident, "the model was down")
    held = await reply_mod.retry_summon(ident)
    assert held.action == "awaiting_approval", held
    return ident


async def test_an_older_conversation_reads_its_author_again_before_it_is_sent(x):
    asked = await _stored_before(x, x.say(at(10), "@KazmaAI please explain Harbor"))
    x.store.suppress(_recipient_key(ACCOUNT, SAM))
    refused = await approve(x, asked)
    assert not refused.ok and refused.reason == REASONS["opt_out"]
    assert x.lookups == [asked] and x.posted == []


async def test_an_older_conversation_whose_author_cannot_be_read_is_refused_and_says_what_to_do(x):
    asked = await _stored_before(x, x.say(at(10), "@KazmaAI please explain Harbor"))
    x.readable = False
    refused = await approve(x, asked)
    assert not refused.ok and x.posted == []
    assert refused.reason == REASONS["recipient"]
    assert "can read posts, then approve again" in refused.reason and "اعتمد الرد مجددًا" in refused.reason
    # Once X answers, the same approval goes through: the author is not suppressed.
    x.readable = True
    assert (await approve(x, asked)).ok
    assert len(x.posted) == 1


async def test_an_older_mention_that_itself_says_stop_is_not_answered(x):
    asked = x.say(at(10), "@KazmaAI لو سمحت توقف")
    assert x.store.claim(summon_id=asked, parent_id=asked, target_handle="sam", summoner="sam",
                         parent_text="@KazmaAI لو سمحت توقف", summon_text="@KazmaAI لو سمحت توقف")
    x.store.mark_skipped(asked, "trigger phrase absent")
    assert (await reply_mod.retry_summon(asked)).reason == REASONS["opt_out"]
    assert x.store.get(asked).status == "skipped" and x.posted == []


async def test_a_stop_filed_for_the_account_connected_before_is_looked_up_again(x):
    """The key names the account too: another account's key finds nothing here."""
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    x.account = replace(x.account, account_id="404")
    assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
    x.store.suppress(_recipient_key("404", SAM))
    refused = await approve(x, asked)
    assert not refused.ok and refused.reason == REASONS["opt_out"]
    assert x.lookups == [asked] and x.posted == []


async def test_what_an_earlier_attempt_knew_is_recovered_from_its_history(x, monkeypatch):
    """History keeps each attempt's decision as JSON text."""
    from kazma_core.x_api.consent import mention_facts
    from kazma_core.x_api.context import ContextSnapshot

    seen = ContextSnapshot(source_id="5", author_handle="sam", text="Source", verified_source=True,
                           author_resolved=True, transcript="[@sam] Source")
    facts = mention_facts({"author_id": SAM, "text": "@KazmaAI please explain"}, account_id=ACCOUNT, handle="KazmaAI")
    row = dict(summon_id="6", parent_id="5", target_handle="sam", summoner="sam", parent_text="Source",
               summon_text="@KazmaAI please explain")
    assert x.store.claim(**row)
    x.store.record_decision("6", draft="First", subject_id="", decision={
        "context": seen.to_dict(), "summon_context": {"recipient_facts": facts}})
    x.store.mark_failed("6", "the check was down")
    assert x.store.release("6") and x.store.claim(**row)  # the second attempt starts with nothing
    x.store.mark_failed("6", "the model was down")
    assert x.store.get("6").decision == {}
    captured = {}

    async def handle(**kwargs):
        captured.update(kwargs)
        return reply_mod.SummonResult(True, "awaiting_approval")

    monkeypatch.setattr(reply_mod, "handle_summon", handle)
    await reply_mod.retry_summon("6")
    assert captured["context"] == seen
    assert captured["recipient_facts"] == facts


async def test_the_roast_command_keeps_the_author_and_the_whole_post(x, monkeypatch):
    from kazma_gateway.agent_handler.commands import _try_x_command
    from kazma_gateway.gateway import IncomingMessage

    captured, sent = {}, []

    async def handle(**kwargs):
        captured.update(kwargs)
        return reply_mod.SummonResult(False, "skipped", reason="captured")

    async def send(out):
        sent.append(out.text)

    monkeypatch.setattr(reply_mod, "handle_summon", handle)
    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:42")
    post = x.say(at(10), "Harbor is…", note_tweet={"text": "Harbor is open all night"})
    message = IncomingMessage(platform="telegram", sender_id="telegram:42", text=f"/x roast {post}",
                              context_metadata={"chat_id": 42})
    store = SimpleNamespace(get=AsyncMock(return_value={"chat_id": 42}))
    assert await _try_x_command(message, store, SimpleNamespace(send=send, adapters=[]), "gw-tg-42")
    assert captured, sent
    assert captured["parent_text"] == "Harbor is open all night"
    assert captured["recipient_facts"]["recipient"] == _recipient_key(ACCOUNT, SAM)


# ── what counts as stop, in both languages ────────────────────────────────

SAME_MEANING = [
    ("stop", "أوقف", True),
    ("Stop.", "توقف.", True),
    ("please stop", "من فضلك توقف", True),
    ("Please stop!", "لو سمحت توقف!", True),
    ("kindly stop", "رجاءً توقف", True),
    ("please, please stop", "أرجوك لو سمحت توقف", True),
    ("stop please", "توقف من فضلك", True),
    ("stop, please", "توقف الرجاء", True),
    ("please stop now", "إذا سمحت توقف الآن", True),
    ("please stop", "الرجاء التوقف", True),
    ("stop replying", "أوقف الردود", True),
    ("stop the spam", "أوقف الإزعاج", True),
    ("do not reply", "لاترد", True),
    ("please don't reply to me", "من فضلك لاترد علي", True),
    ("please do not reply", "لو سمحت لا ترد", True),
    ("why don't you reply to me?", "ليش لاترد علي؟", False),
    ("please stop replying", "الرجاء التوقف عن الرد", True),
    ("how do I stop the notifications?", "كيف أوقف التنبيهات؟", False),
    ("please explain how to stop the notifications", "من فضلك اشرح لي كيف أوقف التنبيهات", False),
    ("the app stopped working", "توقف التطبيق عن العمل", False),
    ("I want to stop the music", "أريد أن أوقف الموسيقى", False),
    ("the bus stop is closed", "مكان توقف الحافلة مغلق", False),
    ("please help", "من فضلك ساعدني", False),
    ("please", "من فضلك", False),
]


@pytest.mark.parametrize(("english", "arabic", "stops"), SAME_MEANING)
def test_the_same_request_counts_the_same_in_both_languages(english, arabic, stops):
    for text in (english, "@KazmaAI " + english, arabic, "@KazmaAI " + arabic):
        assert opts_out(text) is stops, text


# ── a long post says it past its first 280 characters ─────────────────────

LONG = "@KazmaAI please explain " + "the Harbor release and its notes " * 8


@pytest.mark.parametrize("ending", ["Do not reply to me.", "لا ترد علي"])
async def test_a_stop_in_the_long_part_of_a_post_is_seen(x, ending):
    x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    x.say(at(20), LONG[:270] + "…", note_tweet={"text": LONG + ending})
    rows = await poll(x)
    assert suppressed(x) and [row["reason"] for row in rows] == ["recipient opted out"]
    assert not (await approve(x, at(10))).ok
    assert x.posted == []


async def test_a_long_question_is_drafted_from_its_whole_text(x):
    asked = x.say(at(20), LONG[:270] + "…", note_tweet={"text": LONG + "and the last word is lighthouse"})
    rows = await poll(x)
    assert [row["action"] for row in rows] == ["awaiting_approval"]
    stored = x.store.get(asked)
    assert stored.summon_text.endswith("lighthouse") and stored.parent_text.endswith("lighthouse")
    assert not suppressed(x)


async def test_a_long_part_that_is_not_one_does_not_stop_the_poll(x):
    asked = x.say(at(10), "@KazmaAI please explain Harbor", note_tweet="unexpected")
    assert [row["mention"] for row in await poll(x)] == [asked]


def test_the_whole_post_decides_whether_a_reply_was_asked_for():
    from kazma_core.x_api.consent import mention_facts

    long = {"author_id": SAM, "text": "@KazmaAI please explain…",
            "note_tweet": {"text": "@KazmaAI please explain, or do not reply"}}
    assert _asks_for_reply(long["text"], "KazmaAI")
    assert not mention_facts(long, account_id=ACCOUNT, handle="KazmaAI")["requested"]


# ── more mentions between two polls than one poll reads ───────────────────


def _flood(x, count: int, *, first: float) -> list[str]:
    return [x.say(at(first + n), f"@KazmaAI hello {n}", author=LEE) for n in range(count)]


async def test_a_stop_under_a_flood_is_read_by_the_next_poll(x):
    x.page_size = 25  # three pages of 25, so the flood stays small
    x.cfg = replace(x.cfg, trigger="please")
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    assert x.store.get(asked).status == "awaiting_approval"
    x.say(at(20), "@KazmaAI STOP")
    flood = _flood(x, 100, first=30)
    x.pages.clear()

    first = await poll(x)
    assert len(x.pages) == 3 and not suppressed(x)
    assert {row["mention"] for row in first} == set(flood[25:])
    assert x.store.get_since_id(account_id=ACCOUNT) == asked  # not past what was not read

    late = x.say(at(200), "@KazmaAI please tell me more", author=LEE)
    x.pages.clear()
    second = await poll(x)
    assert len(x.pages) <= 3 and suppressed(x)
    assert {row["mention"] for row in second} == {*flood[:25], at(20)}
    refused = await approve(x, asked)
    assert not refused.ok and refused.reason == REASONS["opt_out"] and x.posted == []

    third = await poll(x)  # what came meanwhile is next, and then it is quiet
    assert [row["mention"] for row in third] == [late]
    x.pages.clear()
    assert await poll(x) == [] and len(x.pages) == 1
    assert x.store.get_since_id(account_id=ACCOUNT) == late


async def test_a_flood_of_several_polls_is_read_once_each_and_bounded(x):
    x.page_size = 25
    x.cfg = replace(x.cfg, trigger="please")
    x.say(at(1), "@KazmaAI hello", author=LEE)
    await poll(x)
    flood = _flood(x, 200, first=30)
    seen: list[str] = []
    for _ in range(4):
        x.pages.clear()
        seen += [row["mention"] for row in await poll(x)]
        assert len(x.pages) <= 3
    assert sorted(seen) == sorted(flood)
    assert x.store.get_since_id(account_id=ACCOUNT) == flood[-1]


async def test_a_refresh_during_a_flood_loses_nothing(x):
    """Refresh reads the newest mentions whatever the cursor says; what it did
    not come down to stays unread."""
    x.page_size = 25
    x.cfg = replace(x.cfg, trigger="please")
    asked = x.say(at(10), "@KazmaAI please explain Harbor")
    await poll(x)
    x.say(at(20), "@KazmaAI توقف")
    _flood(x, 100, first=30)
    await poll(x, ignore_cursor=True)
    assert x.store.get_since_id(account_id=ACCOUNT) == asked and not suppressed(x)
    _flood(x, 100, first=300)
    await poll(x, ignore_cursor=True)
    for _ in range(3):
        await poll(x)
    assert suppressed(x)


async def test_nothing_is_sent_without_a_person_while_mentions_are_unread(x, monkeypatch):
    modes = []

    async def handle(**kwargs):
        modes.append(kwargs["force_mode"])
        return reply_mod.SummonResult(False, "skipped", reason="captured")

    monkeypatch.setattr(reply_mod, "handle_summon", handle)
    x.page_size, x.cfg = 25, replace(x.cfg, mode=MODE_AUTO)
    x.say(at(1), "@KazmaAI hello", author=LEE)
    await poll(x)
    assert modes == [""]  # the control: everything was read, the mode is the owner's
    _flood(x, 80, first=30)
    modes.clear()
    await poll(x)
    assert set(modes) == {MODE_DRAFT}
    modes.clear()
    await poll(x)
    assert set(modes) == {MODE_DRAFT} and len(modes) == 5
    x.say(at(300), "@KazmaAI hello again", author=LEE)
    modes.clear()
    await poll(x)
    assert modes == [""]
    # Replies that are off stay off: the hold never turns drafting on.
    x.cfg = replace(x.cfg, mode="off")
    _flood(x, 80, first=400)
    modes.clear()
    await poll(x)
    assert set(modes) == {""}


async def test_more_than_one_poll_in_a_single_second_still_moves_on(x):
    x.page_size = 25
    x.cfg = replace(x.cfg, trigger="please")
    x.say(at(1), "@KazmaAI hello", author=LEE)
    await poll(x)
    x.say(at(20), "@KazmaAI STOP")
    same = [x.say(at(30, n), f"@KazmaAI hello {n}", author=LEE) for n in range(90)]
    seen = []
    for _ in range(3):
        seen += [row["mention"] for row in await poll(x)]
    assert set(same) <= set(seen) and suppressed(x)


# ── the first read of an account ──────────────────────────────────────────


@pytest.fixture
def model(x, monkeypatch):
    """The real drafting and checks against a model that only counts."""
    from kazma_core.x_api import model_selection

    calls: list[int] = []

    class Client:
        async def chat(self, _messages, *, max_tokens, **_kw):
            calls.append(max_tokens)
            return SimpleNamespace(content="The release notes list every change.", usage={}, finish_reason="stop")

    async def client(_role):
        return Client()

    monkeypatch.setattr(model_selection, "get_x_client", client)
    monkeypatch.setattr(reply_mod, "draft_reply", x.real_draft)
    return calls


def _spent() -> int:
    from kazma_core.x_api.ai_budget import budget_status

    return budget_status()["usage"]["calls"]


async def test_a_first_read_takes_in_a_year_and_answers_only_the_last_day(x, model, monkeypatch):
    from kazma_core.x_api import consent

    readers: list[int] = []
    judge = consent.opts_out
    monkeypatch.setattr(consent, "opts_out", lambda text: readers.append(threading.get_ident()) or judge(text))
    fresh = [x.say(at(n), f"@KazmaAI please explain part {n}", author=LEE) for n in range(6)]
    old = [x.say(at(-25 * 3600 - n * 364 * DAY / 793), f"@KazmaAI please explain {n}", author=LEE) for n in range(793)]
    stop = x.say(at(-300 * DAY), "@KazmaAI لو سمحت توقف")
    assert len(x.mentions) == 800
    before, pages, results = _spent(), [], []
    for _ in range(3):
        x.pages.clear()
        results.append(await poll(x))
        pages.append(len(x.pages))
    # Nine requests; each later poll asks once more for the post it goes on from.
    assert pages == [3, 3, 3] and [len(rows) for rows in results] == [300, 299, 201]
    by_id = {row["mention"]: row for rows in results for row in rows}
    assert set(by_id) == {*fresh, *old, stop}
    # The opt-out of 300 days ago counts, and who wrote each mention is kept.
    assert suppressed(x) and by_id[stop]["reason"] == "recipient opted out"
    assert {by_id[ident]["action"] for ident in fresh} == {"awaiting_approval"}
    assert {by_id[ident]["reason"] for ident in old} == {REASONS["before_start"]}
    assert {x.store.get(ident).status for ident in old[::50]} == {"skipped"}
    assert x.store.get(old[-1]).recipient["recipient"] == _recipient_key(ACCOUNT, LEE)
    # One draft and four checks for each fresh mention, none for the rest.
    assert len(model) == 5 * len(fresh) == _spent() - before
    # Texts are read off the loop that serves everyone else; on it, only the one being drafted for.
    assert len(readers) > 800 and readers.count(threading.get_ident()) == len(fresh)
    x.pages.clear()
    assert await poll(x) == [] and len(x.pages) == 1
    assert x.store.get_since_id(account_id=ACCOUNT) == fresh[-1]


async def test_the_second_poll_of_the_first_read_still_answers_the_fresh_ones(x):
    x.page_size = 25
    fresh = [x.say(at(n), f"@KazmaAI please explain {n}", author=LEE) for n in range(80)]
    old = [x.say(at(-2 * DAY - n), f"@KazmaAI please explain {n}", author=LEE) for n in range(40)]
    first, second = await poll(x), await poll(x)
    assert {row["mention"] for row in first} == set(fresh[5:])
    assert {row["action"] for row in first} == {"awaiting_approval"}
    drafted = {row["mention"] for row in second if row["action"] == "awaiting_approval"}
    assert drafted == set(fresh[:5]) and {row["mention"] for row in second} == {*fresh[:5], *old}


async def test_control_after_a_long_stop_old_mentions_are_answered_as_before(x):
    x.store.set_since_id(at(-30 * DAY), account_id=ACCOUNT)
    asked = x.say(at(-20 * DAY), "@KazmaAI please explain Harbor")
    assert [row["action"] for row in await poll(x)] == ["awaiting_approval"]
    assert x.store.get(asked).draft_text


async def test_retry_on_an_older_mention_drafts_it_and_it_can_be_sent(x):
    asked = x.say(at(-40 * DAY), "@KazmaAI please explain Harbor")
    assert [row["reason"] for row in await poll(x)] == [REASONS["before_start"]]
    assert x.store.get(asked).reason == REASONS["before_start"]
    assert (await reply_mod.retry_summon(asked)).action == "awaiting_approval"
    assert (await approve(x, asked)).ok and len(x.posted) == 1


async def test_a_mention_after_an_empty_first_read_is_answered_however_late_it_is_read(x):
    """The day is counted from the first read, not from the poll that finds the mention."""
    assert await poll(x) == []
    with x.store._connect() as conn:
        conn.execute("UPDATE x_mentions_cursor SET started_at = started_at - ?", (5 * DAY,))
    conn.close()
    x.say(at(-3 * DAY), "@KazmaAI please explain Harbor")
    assert [row["action"] for row in await poll(x)] == ["awaiting_approval"]


async def test_the_daily_budget_stops_a_flood_of_fresh_mentions(x, model, monkeypatch):
    from kazma_core.x_api import ai_budget

    limits = {**ai_budget.DEFAULT_LIMITS, "max_daily_calls": _spent() + 10}
    monkeypatch.setattr(ai_budget, "read_limits", lambda: limits)
    for n in range(6):
        x.say(at(n), f"@KazmaAI please explain {n}", author=LEE)
    rows = await poll(x)
    assert len(model) == 10
    assert [row["action"] for row in rows] == ["awaiting_approval"] * 2 + ["failed"] * 4
    assert all("daily budget" in row["reason"] for row in rows[2:]), rows[2:]


@pytest.mark.parametrize(("post", "second"), [
    ({"id": "1", "created_at": "2026-12-10T00:00:00.000Z"}, 1_796_860_800),
    ({"id": "2100705922142073166"}, 1_789_682_295.117),
    ({"id": "2100705922142073166", "created_at": "soon"}, 1_789_682_295.117),
    ({"id": "20"}, None),
    ({"id": "not an id"}, None),
])
def test_when_a_mention_was_written(post, second):
    assert mentions_fire._written_at(post) == (second if second is None else pytest.approx(second, abs=1))


def test_the_page_says_why_in_both_languages_and_settings_says_it_before_the_switch():
    from pathlib import Path

    from kazma_ui.i18n import t

    reason = REASONS["before_start"]
    assert "Older than when you switched this on" in reason and "أقدم من وقت تشغيلك" in reason
    assert len(reason) <= 160  # X Studio's counts of skips cut a reason there
    for lang in ("en", "ar"):
        hint = t("settings.xt.first_read_hint", lang)
        assert "800" in hint and "24" in hint
    page = (Path(__file__).parents[1] / "kazma-ui/kazma_ui/templates/settings.html").read_text(encoding="utf-8")
    switch = page.index("settings.xt.enable'")
    assert switch < page.index("settings.xt.first_read_hint'") < page.index('id="xr-model-section"')


@pytest.mark.parametrize(("read", "more", "gap", "expected"), [
    ((20, 30), False, None, (10, 30)),    # all of it: the cursor may move
    ((20, 30), True, None, (20, 30)),     # cut: 10 to 20 is unread
    ((10, 30), True, None, (10, 30)),     # cut, but it came down to the cursor
    ((15, 20), True, (20, 30), (15, 30)),  # going on, cut again
    ((15, 20), False, (20, 30), (10, 30)),  # going on, done
    ((), False, (20, 30), (10, 30)),      # going on, nothing was left
    ((25, 40), True, (20, 30), (20, 40)),  # a refresh that met the read stretch
    ((35, 40), True, (20, 30), (35, 40)),  # a refresh that did not: read it again
])
def test_how_far_a_read_reached(read, more, gap, expected):
    posts = [{"id": str(ident)} for ident in read]
    until, top = map(str, gap) if gap else ("", "")
    low, high = mentions_fire._reached(posts, more=more, since="10", until=until, top=top)
    assert (low, high) == tuple(map(str, expected))


def test_the_unread_stretch_is_one_accounts_and_ends_with_the_cursor(x):
    x.store.set_unread_mentions("5", "9", account_id="1")
    assert x.store.unread_mentions(account_id="1") == ("5", "9")
    assert x.store.get_since_id(account_id="1") == ""
    assert x.store.unread_mentions(account_id="2") == ("", "")
    began = x.store.first_read_at(account_id="2")
    x.store.set_unread_mentions("5", "9", account_id="2")
    x.store.set_since_id("9", account_id="1")
    assert x.store.unread_mentions(account_id="1") == ("", "")
    assert x.store.first_read_at(account_id="2") == began > time.time() - 60


def test_an_older_store_gains_the_columns(tmp_path):
    import sqlite3

    from kazma_core.x_api.reply_store import _CREATE, XReplyStore

    older = re.sub(r"(?m)^    (?:recipient_json|until_id|top_id|started_at) .*\n", "", _CREATE)
    path = tmp_path / "older.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(older)
        conn.execute("INSERT INTO x_replies (summon_id, created_at, updated_at) VALUES ('7', 1, 1)")
        conn.execute("INSERT INTO x_mentions_cursor VALUES ('mentions', '7', 1)")
    conn.close()
    store = XReplyStore(path)
    assert store.get("7").recipient == {} and store.get_since_id() == "7"
    store.keep_recipient("7", {"recipient": "a" * 64})
    assert store.get("7").recipient == {"recipient": "a" * 64}


def test_the_person_is_forgotten_with_the_conversation(x):
    """Expiry clears every column that came from a person, this one too."""
    from contextlib import closing

    facts = {"account_id": ACCOUNT, "recipient": "a" * 64, "requested": True}
    assert x.store.claim(summon_id="7", parent_id="7", target_handle="sam", summoner="sam", recipient=facts)
    with closing(x.store._connect()) as conn, conn:
        assert json.loads(conn.execute("SELECT recipient_json FROM x_replies").fetchone()[0]) == facts
        x.store._retire(conn, "default", "7", time.time())
        assert conn.execute("SELECT recipient_json FROM x_replies").fetchone()[0] == "{}"


async def test_two_approvals_of_an_older_conversation_send_once(x):
    asked = await _stored_before(x, x.say(at(10), "@KazmaAI please explain Harbor"))
    token = x.store.get(asked).approval_token
    done = await asyncio.gather(*(reply_mod.approve_summon(asked, approval_token=token) for _ in range(2)))
    assert sorted(result.ok for result in done) == [False, True]
    assert len(x.posted) == 1
