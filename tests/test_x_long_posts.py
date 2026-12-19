"""A Premium account's posts and replies are not cut at 280 characters.

Live, 19 December 2026: "@KazmaAI What is your position on Kuwait?" got no
reply: "draft has weighted length 513; cap is 280". @KazmaAI has X Premium, and
X allows such an account 25,000 characters ("At most 280 characters unless the
account has X Premium", docs.x.com, create-post). Kazma never asked X for it,
so the length "Full" meant nothing.

The control of each test is the same account without Premium: 280 holds.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from kazma_core.x_api.account_binding import record_account
from kazma_core.x_api.capabilities import draft_char_cap, prompt_length_rule, public_char_cap
from kazma_core.x_api.config import XCredentials, get_x_config
from kazma_core.x_api.policy import evaluate_post

from tests._x_world import at, poll, x_world

CREDENTIALS = XCredentials("k", "s", "t", "ts")
LONG = ("Kuwait is my home, and here is why that matters to the people who ask. " * 8).strip()


@pytest.fixture
def x(tmp_path, monkeypatch):
    yield from x_world(tmp_path, monkeypatch)


@pytest.fixture
def connected(monkeypatch):
    """Settings' Test of the X account, answered by X with *subscription*."""
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api import config

    monkeypatch.setattr(config, "_load_credentials", lambda: CREDENTIALS)

    def test(subscription: str | None, credentials: XCredentials = CREDENTIALS):
        me = {"id": "123", "username": "KazmaAI", "protected": False}
        record_account(credentials, me if subscription is None else {**me, "subscription_type": subscription})
        return get_x_config()

    yield test
    get_config_store().delete("connectors.x.account")


@pytest.mark.parametrize("subscription,cap", [("Basic", 25000), ("Premium", 25000), ("PremiumPlus", 25000),
                                              ("None", 280), ("", 280), (None, 280)])
def test_the_cap_is_what_x_allows_this_account(connected, subscription, cap):
    cfg = connected(subscription)
    assert cfg.long_posts is (cap > 280)
    assert public_char_cap(cfg.max_chars) == draft_char_cap() == cap
    said = evaluate_post(LONG, cfg=replace(cfg, enabled=True), check_history=False)
    assert ("280" in said.reason) is (cap == 280), said.reason


def test_another_accounts_premium_does_not_count(connected):
    assert connected("Premium", XCredentials("other", "s", "t", "ts")).long_posts is False
    assert connected("Premium").long_posts is True  # the control


def test_the_owners_own_ceiling_still_holds(connected, monkeypatch):
    cfg = connected("Premium")
    assert public_char_cap(600) == 600
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: replace(cfg, max_chars=600))
    assert draft_char_cap() == 600


def test_the_model_is_told_the_real_limit(connected):
    connected("None")
    assert prompt_length_rule() == "- 280 characters maximum. Shorter lands harder."
    connected("Premium")
    rule = prompt_length_rule()
    assert "280 characters maximum" not in rule and "Show more" in rule and "length choice" in rule


async def test_x_is_asked_whether_the_account_has_premium(monkeypatch):
    from kazma_core.x_api.client import XClient

    asked = []

    async def request(_self, method, path, **_kw):
        asked.append((method, path))
        return {"data": {"id": "123", "username": "KazmaAI", "subscription_type": "Premium"}}

    monkeypatch.setattr(XClient, "_request", request)
    assert (await XClient(CREDENTIALS).verify_credentials())["subscription_type"] == "Premium"
    assert "subscription_type" in asked[0][1]


@pytest.mark.parametrize("premium", [True, False])
async def test_a_long_answer_goes_out_whole_on_a_premium_account(x, monkeypatch, premium):
    from kazma_core.x_api.stance import Subject

    tries = []

    async def draft(**kwargs):
        tries.append(kwargs.get("shorter_than", 0))
        return LONG if len(tries) == 1 else "Kuwait is my home."

    monkeypatch.setattr("kazma_core.x_api.reply.draft_reply", draft)
    x.account = replace(x.account, long_posts=premium, max_chars=25000)
    x.cfg = replace(x.cfg, subjects=(Subject(id="kuwait", match=("Kuwait",), side="support", target="Kuwait"),))
    ident = x.say(at(10), "@KazmaAI What is your position on Kuwait?")
    assert (await poll(x))[0]["action"] == "awaiting_approval", x.store.get(ident).reason
    assert x.store.get(ident).draft_text == (LONG if premium else "Kuwait is my home.")
    assert len(tries) == (1 if premium else 2)


def test_a_thread_is_still_split_at_280(connected):
    """Splitting into a thread is the owner's wish for short posts: Premium does not undo it."""
    import asyncio
    import json

    from kazma_ui.x_api import XPreviewBody, x_preview

    connected("Premium")
    answer = json.loads(asyncio.run(x_preview(XPreviewBody(text=LONG, split_numbering="none"))).body)
    assert answer["ok"] and len(answer["segments"]) >= 2, answer
    assert json.loads(asyncio.run(x_preview(XPreviewBody(text=LONG))).body)["max_chars"] == 25000
