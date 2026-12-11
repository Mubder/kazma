"""Mention pagination, a bounded 429, and a filtered stream that stays off.

Fixtures only. No live X call. Neutral names (Harbor, Northwind).
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from kazma_core.x_api.client import XApiError, XClient

_LOGGER = "kazma_core.x_api.mentions_fire"


def _query(path: str) -> dict[str, str]:
    return {key: values[-1] for key, values in parse_qs(urlsplit(path).query).items()}


class _Pages:
    def __init__(self, pages: dict[str, dict], *, refuse_100: bool = False) -> None:
        self.pages = pages
        self.refuse_100 = refuse_100
        self.paths: list[str] = []

    async def __call__(self, path: str, *, action: str, tweet_id: str = "") -> dict:
        self.paths.append(path)
        query = _query(path)
        if self.refuse_100 and query.get("max_results") == "100":
            raise XApiError("max_results is not accepted", status=400)
        token = query.get("pagination_token", "")
        return self.pages[token]


def _client(fetch: _Pages) -> XClient:
    client = XClient(None)
    client._read_context = fetch  # type: ignore[method-assign]
    return client


def _mention_page(ids: list[str], token: str = "", *, result_count: int | None = None) -> dict:
    meta: dict[str, object] = {}
    if result_count is not None:
        meta["result_count"] = result_count
    if token:
        meta["next_token"] = token
    return {
        "data": [{"id": tweet_id, "text": f"Harbor {tweet_id}", "author_id": "9"} for tweet_id in ids],
        "includes": {"users": [{"id": "9", "username": "owner"}]},
        "meta": meta,
    }


@pytest.mark.asyncio
async def test_forty_mentions_are_not_trimmed_to_twenty_five():
    first = [str(1000 + i) for i in range(20)]
    second = [str(2000 + i) for i in range(20)]
    fetch = _Pages({
        "": _mention_page(first, "page-2", result_count=100),
        "page-2": _mention_page(second, result_count=20),
    })
    tweets, includes, pages = await _client(fetch).read_mention_pages("42")
    assert pages == 2
    assert len(tweets) == 40
    assert [tweet["id"] for tweet in tweets] == first + second
    assert includes["users"][0]["username"] == "owner"
    assert all(_query(path)["max_results"] == "100" for path in fetch.paths)
    assert _query(fetch.paths[1])["pagination_token"] == "page-2"


@pytest.mark.asyncio
async def test_a_page_size_x_refuses_is_read_once_at_the_smaller_size():
    fetch = _Pages({"": _mention_page(["7"])}, refuse_100=True)
    tweets, _includes, pages = await _client(fetch).read_mention_pages("42")
    assert pages == 1 and [tweet["id"] for tweet in tweets] == ["7"]
    assert _query(fetch.paths[0])["max_results"] == "100"
    assert _query(fetch.paths[1])["max_results"] == "25"
    assert len(fetch.paths) == 2


@pytest.mark.asyncio
async def test_mention_pages_stop_at_three():
    fetch = _Pages({
        "": _mention_page(["1"], "a", result_count=100),
        "a": _mention_page(["2"], "b", result_count=100),
        "b": _mention_page(["3"], "c", result_count=100),
        "c": _mention_page(["4"], result_count=100),
    })
    tweets, _includes, pages = await _client(fetch).read_mention_pages("42")
    assert pages == 3
    assert [tweet["id"] for tweet in tweets] == ["1", "2", "3"]
    assert len(fetch.paths) == 3


@pytest.mark.asyncio
async def test_a_short_page_with_a_next_token_is_one_read():
    """The live quiet poll: one old post, a token, then an empty page."""
    fetch = _Pages({
        "": _mention_page(["1"], "more", result_count=1),
        "more": _mention_page([], result_count=0),
    })
    tweets, _includes, pages = await _client(fetch).read_mention_pages("42")
    assert len(fetch.paths) == 1
    assert pages == 1
    assert [tweet["id"] for tweet in tweets] == ["1"]


@pytest.mark.asyncio
async def test_a_full_page_follows_the_next_token_once():
    ids = [str(10 + i) for i in range(5)]
    fetch = _Pages({
        "": _mention_page(ids, "more", result_count=5),
        "more": _mention_page(["99"], "again", result_count=1),
    })
    tweets, _includes, pages = await _client(fetch).read_mention_pages("42", max_results=5)
    assert len(fetch.paths) == 2
    assert pages == 2
    assert [tweet["id"] for tweet in tweets] == ids + ["99"]
    assert "pagination_token" not in _query(fetch.paths[0])
    assert _query(fetch.paths[1])["pagination_token"] == "more"


def test_planted_old_reader_follows_a_short_page():
    """The old reader followed next_token whenever X sent one."""
    pages = {
        "": {"result_count": 1, "next_token": "more"},
        "more": {"result_count": 0},
    }
    token = ""
    reads = 0
    while reads < 3:
        meta = pages[token]
        reads += 1
        token = str(meta.get("next_token") or "")
        if not token:
            break
    assert reads == 2


@pytest.mark.asyncio
async def test_poll_once_keeps_every_page_it_read(monkeypatch):
    import kazma_core.x_api.mentions_fire as mf
    from kazma_core.x_api.config import XCredentials
    from kazma_core.x_api.reply_store import reset_reply_store
    from kazma_core.x_api.stance import MODE_DRAFT, ReplyConfig

    reset_reply_store()
    monkeypatch.setattr(mf, "_identity", None)
    ids = [str(3000 + i) for i in range(40)]

    class _Xcfg:
        def can_post(self):
            return True

        credentials = XCredentials("k", "s", "t", "ts")

    class _PollClient:
        def __init__(self, *_a, **_k):
            self.mention_calls = 0

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def read_mention_pages(self, uid, *, start_time="", max_results=100):
            assert uid == "1" and max_results == 100
            return (
                [{"id": tweet_id, "text": "@KazmaAI", "author_id": "9"} for tweet_id in ids],
                {"users": [{"id": "9", "username": "stranger"}]},
                2,
            )

        async def get_mentions(self, *_a, **_k):
            self.mention_calls += 1
            raise AssertionError("one page")

    monkeypatch.setattr("kazma_core.x_api.client.XClient", _PollClient)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    cfg = ReplyConfig(
        enabled=True, mode=MODE_DRAFT, summoners=("owner",), trigger="",
        max_replies_per_day=50, max_replies_per_target_per_day=50,
        cooldown_per_thread_s=0, min_target_followers=0, poll_interval_s=600,
    )
    rows = await mf.poll_once(cfg=cfg)
    assert len(rows) == 40
    assert {row["mention"] for row in rows} == set(ids)


class _Stop(Exception):
    pass


def _run_loop(monkeypatch, error: Exception, polls: int) -> list[float]:
    from kazma_core.x_api import health, mentions_fire, stance

    monkeypatch.setattr(stance, "get_reply_config",
                        lambda: type("Cfg", (), {"poll_interval_s": 60, "can_draft": lambda self: True})())
    monkeypatch.setattr(health, "record_cycle", lambda *_a, **_k: None)

    async def failing_poll(**_kw):
        raise error

    monkeypatch.setattr(mentions_fire, "poll_once", failing_poll)
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(float(seconds))
        if len(slept) >= polls:
            raise _Stop

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(_Stop):
        asyncio.run(mentions_fire._loop(60.0))
    return slept


def test_five_rate_limits_sleep_until_reset_and_do_not_back_off_for_an_hour(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOGGER)
    slept = _run_loop(monkeypatch, XApiError("Too many", status=429, retry_after_seconds=10), polls=5)
    assert slept == [10.0, 10.0, 10.0, 10.0, 10.0]
    assert not any("backing off" in record.getMessage() for record in caplog.records)


def test_a_far_reset_waits_one_poll_plus_a_cushion():
    from kazma_core.x_api.mentions_fire import _RATE_CUSHION_S, _rate_limit_wait

    near = XApiError("Too many", status=429, rate_limit_reset=1_700_000_010)
    assert _rate_limit_wait(near, poll_interval=600, now=1_700_000_000) == 10
    far = XApiError("Too many", status=429, rate_limit_reset=9_999_999_999)
    assert _rate_limit_wait(far, poll_interval=600, now=1_700_000_000) == 600 + _RATE_CUSHION_S


def test_five_refusals_still_back_off_for_an_hour(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOGGER)
    slept = _run_loop(monkeypatch, XApiError("Forbidden", status=403), polls=5)
    assert 3600.0 in slept
    assert any("backing off" in record.getMessage() for record in caplog.records)


def test_quiet_polls_grow_the_wait_then_a_mention_and_refresh_reset_it(monkeypatch):
    """Fake clock: sleep is recorded, not waited. Three empty polls, then double."""
    from kazma_core.x_api import health, mentions_fire, stance

    mentions_fire._reset_quiet_interval()
    monkeypatch.setattr(
        stance, "get_reply_config",
        lambda: type("Cfg", (), {"poll_interval_s": 600, "can_draft": lambda self: True})(),
    )
    recorded: list[float] = []

    def record(*_args, **kwargs):
        recorded.append(float(kwargs["interval"]))

    monkeypatch.setattr(health, "record_cycle", record)
    script = [[], [], [], [], [], [{"mention": "9"}], [], [], [], [], [], []]

    async def poll(**_kwargs):
        item = script.pop(0)
        mentions_fire._note_quiet_poll(found_new=bool(item))
        return item

    monkeypatch.setattr(mentions_fire, "poll_once", poll)
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(float(seconds))
        if len(slept) == 11:
            mentions_fire._reset_quiet_interval()
        if len(slept) >= 12:
            raise _Stop

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(_Stop):
        asyncio.run(mentions_fire._loop(600.0))
    expected = [600, 600, 1200, 2400, 3600, 600, 600, 600, 1200, 2400, 3600, 600]
    assert slept == expected
    assert recorded == expected
    mentions_fire._reset_quiet_interval()


def test_planted_control_no_backoff_keeps_the_configured_interval():
    """Without the quiet rule, empty polls keep the configured wait."""
    from kazma_core.x_api.mentions_fire import (
        _note_quiet_poll,
        _quiet_interval,
        _reset_quiet_interval,
    )

    base = 600.0
    wait = base
    for _ in range(6):
        wait = base
    assert wait == base
    _reset_quiet_interval()
    for _ in range(6):
        _note_quiet_poll(found_new=False)
    assert _quiet_interval(base) == 3600.0
    assert _quiet_interval(3600) == 3600
    assert _quiet_interval(2000) == 3600
    _reset_quiet_interval()
    assert _quiet_interval(base) == base


@pytest.mark.asyncio
async def test_refresh_returns_the_quiet_wait_to_the_configured_interval(monkeypatch):
    from kazma_core.x_api import mentions_fire

    mentions_fire._reset_quiet_interval()
    for _ in range(6):
        mentions_fire._note_quiet_poll(found_new=False)
    assert mentions_fire._quiet_interval(600) == 3600

    class _Xcfg:
        def can_post(self):
            return False

    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())
    rows = await mentions_fire.poll_once(cfg=object(), ignore_cursor=True)
    assert rows == []
    assert mentions_fire._quiet_interval(600) == 600
    mentions_fire._reset_quiet_interval()


@pytest.mark.asyncio
async def test_settings_save_returns_the_quiet_wait_to_the_configured_interval(monkeypatch):
    from contextlib import nullcontext

    from kazma_core.x_api import mentions_fire

    mentions_fire._reset_quiet_interval()
    for _ in range(6):
        mentions_fire._note_quiet_poll(found_new=False)
    assert mentions_fire._quiet_interval(600) == 3600
    monkeypatch.setattr("kazma_core.x_api.ownership.x_work_scope", lambda _tenant: nullcontext)
    monkeypatch.setattr(
        "kazma_core.x_api.stance.get_reply_config",
        lambda: type("Cfg", (), {"can_draft": lambda self: False})(),
    )
    monkeypatch.setattr("kazma_core.x_api.filtered_stream.filtered_stream_status", lambda: "off")
    assert await mentions_fire.ensure_mentions_loop() is False
    assert mentions_fire._quiet_interval(600) == 600
    mentions_fire._reset_quiet_interval()


def test_negative_control_the_old_counter_backs_off_on_a_rate_limit():
    """The loop used to count every exception, including HTTP 429."""
    errors = 0
    wait = 60.0
    for _ in range(5):
        try:
            raise XApiError("Too many", status=429)
        except Exception:
            errors += 1
            if errors >= 5:
                wait = 3600.0
                errors = 0
    assert wait == 3600.0 and errors == 0


@pytest.fixture
def env(tmp_path, monkeypatch):
    from kazma_core.x_api import health
    from kazma_core.x_api.reply_store import reset_reply_store

    monkeypatch.setattr(health, "_cycles", {})
    for name, value in (
        ("_stale_paged", False), ("_refused_count", 0), ("_refused_paged", False),
        ("_usage_entitled", None), ("_usage_body", None),
    ):
        if hasattr(health, name):
            setattr(health, name, value)
    reset_reply_store(tmp_path / "replies.db")
    return health


def test_a_rate_limit_is_on_the_health_block_and_is_not_an_incident(env):
    from kazma_core.x_api.publication_store import get_publication_store

    env.record_cycle("mentions", success=True, interval=60, pages=3)
    for _ in range(5):
        env.record_cycle("mentions", success=False, interval=90, error="HTTP 429",
                         rate_limited=True, pages=2)
    loop = env.health_snapshot()["loops"]["mentions"]
    assert loop["pages_read"] == 2
    assert loop["last_429_at"]
    assert loop["last_success_at"]
    assert loop["failures"] == 0
    assert loop["incident"] is False
    assert get_publication_store().summary(tenant_id="default")["pending_notifications"] == 0
    assert env.health_snapshot()["filtered_stream"] == "off"


def test_filtered_stream_stays_off_when_the_probe_allows_it(monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_validation import SettingRejected, validate_setting
    from kazma_core.x_api.entitlement import ENTITLEMENTS_KEY, load_entitlements
    from kazma_core.x_api.filtered_stream import (
        FILTERED_STREAM_KEY,
        _mention_rule,
        _supervise,
        filtered_stream_status,
    )
    from kazma_core.x_api.ownership import x_config_key

    get_config_store().set(x_config_key(ENTITLEMENTS_KEY), {
        "measured_at": 1.0, "mentions": "allowed", "recent_search": "allowed",
        "stream_rules": "allowed",
    })
    assert load_entitlements()["stream_rules"] == "allowed"
    assert filtered_stream_status() == "off"
    assert _mention_rule("KazmaAI") == {"value": "@KazmaAI", "tag": "mentions"}
    assert _mention_rule("@KazmaAI")["value"] == "@KazmaAI"

    class _Client:
        def __init__(self):
            self.rules: list[dict] = []

        async def add_stream_rule(self, rule: dict) -> None:
            self.rules.append(rule)

    client = _Client()
    assert asyncio.run(_supervise(client, handle="KazmaAI")) == "off"
    assert client.rules == []
    monkeypatch.setattr(
        "kazma_core.x_api.filtered_stream.filtered_stream_status", lambda: "on",
    )
    assert asyncio.run(_supervise(client, handle="Northwind")) == "connected"
    assert client.rules == [{"value": "@Northwind", "tag": "mentions"}]
    with pytest.raises(SettingRejected):
        validate_setting(FILTERED_STREAM_KEY, True)
    assert validate_setting(FILTERED_STREAM_KEY, "false")[0] is False


def test_health_words_exist_in_english_and_arabic():
    from pathlib import Path

    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS

    keys = (
        "x_studio.health_pages",
        "x_studio.health_last_429",
        "x_studio.health_stream",
        "x_studio.health_stream_off",
    )
    for key in keys:
        row = TRANSLATIONS[key]
        assert row["en"] and row["ar"] and row["en"] != row["ar"]
    template = Path("kazma-ui/kazma_ui/templates/x_studio.html").read_text(encoding="utf-8")
    script = Path("kazma-ui/kazma_ui/static/js/x_studio.js").read_text(encoding="utf-8")
    for key in keys:
        assert key in (script if key == "x_studio.health_stream_off" else template)
    guide = Path("docs/docs/guide/x-auto-reply.md").read_text(encoding="utf-8")
    assert "Mention polling reads up to three pages" in guide
    assert "البث المرشّح يبقى متوقفاً" in guide
