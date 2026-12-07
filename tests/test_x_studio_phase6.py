"""Phase 6: health the operator can read, one alert path, usage when X allows it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _health():
    import kazma_core.x_api.health as health

    health._cycles.clear()
    for name, value in (
        ("_stale_paged", False),
        ("_refused_count", 0),
        ("_refused_paged", False),
        ("_usage_entitled", None),
        ("_usage_body", None),
    ):
        if hasattr(health, name):
            setattr(health, name, value)
    return health


def _capture(monkeypatch):
    sent: list[tuple[str, str]] = []

    def fake(key, title, detail="", **_kwargs):
        sent.append((key, title))
        return True

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", fake)
    return sent


def _running(monkeypatch):
    monkeypatch.setattr(
        "kazma_core.x_api.mentions_fire.get_mentions_task",
        lambda: SimpleNamespace(done=lambda: False),
    )


def _draftable(monkeypatch, enabled=True):
    monkeypatch.setattr(
        "kazma_core.x_api.stance.get_reply_config",
        lambda: SimpleNamespace(can_draft=lambda: enabled),
    )


def test_poll_lag_is_not_schedule_lateness(monkeypatch):
    health = _health()
    health.record_cycle("mentions", success=True, interval=60)
    last = health._cycles["mentions"]["last_success_at"]
    monkeypatch.setattr(health.time, "time", lambda: last + 40)
    snap = health.health_snapshot()
    assert snap["loops"]["mentions"]["poll_lag_s"] == 40
    assert snap["publication"]["max_schedule_lateness_s"] != 40


def test_stream_says_not_entitled_and_stays_off(monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.entitlement import ENTITLEMENTS_KEY
    from kazma_core.x_api.ownership import x_config_key

    started = []
    monkeypatch.setattr(
        "kazma_core.x_api.mentions_fire.ensure_mentions_loop",
        lambda: started.append("started"),
    )
    health = _health()
    with tenant_scope("default"):
        get_config_store().set(x_config_key(ENTITLEMENTS_KEY), {
            "measured_at": 1.0, "mentions": "allowed", "recent_search": "allowed",
            "stream_rules": "403",
        })
        snap = health.health_snapshot()
    assert snap["filtered_stream"] == "off"
    assert snap["stream"] == "not_entitled"
    assert started == []
    with tenant_scope("default"):
        get_config_store().set(x_config_key(ENTITLEMENTS_KEY), {
            "measured_at": 1.0, "mentions": "allowed", "recent_search": "allowed",
            "stream_rules": "allowed",
        })
        allowed = health.health_snapshot()
    assert allowed["stream"] == "off"
    assert allowed["filtered_stream"] == "off"
    monkeypatch.setattr(
        "kazma_core.x_api.filtered_stream.filtered_stream_status", lambda: "connected",
    )
    with tenant_scope("default"):
        connected = health.health_snapshot()
    assert connected["stream"] == "connected"
    assert started == []


def test_reply_rates_ignore_rows_outside_the_question(tmp_path):
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.reply_store import get_reply_store, reset_reply_store

    health = _health()
    reset_reply_store(tmp_path / "replies.db")
    with tenant_scope("tenant-a"):
        store = get_reply_store()
        store.claim(summon_id="1", parent_id="11", target_handle="h", summoner="s")
        store.record_decision("1", draft="Harbor opens at nine.", subject_id="harbor", decision={
            "context": {"complete": True},
            "evidence": {"hits": 4, "status": "available"},
            "checks": [{"verdict": "unknown"}],
        })
        store.claim(summon_id="2", parent_id="12", target_handle="h", summoner="s")
        store.record_decision("2", draft="Northwind stays shut.", subject_id="northwind", decision={
            "context": {"complete": False},
            "evidence": {"hits": 0, "status": "no_results"},
            "checks": [{"verdict": "pass"}],
        })
        store.claim(summon_id="3", parent_id="13", target_handle="h", summoner="s")
        store.record_decision("3", draft="Unused notes.", subject_id="other", decision={
            "evidence": {"hits": 9, "status": "unused"},
            "checks": [{"verdict": "fail"}],
        })
        snap = health.health_snapshot()["replies"]
    assert snap["context_complete_share"] == 0.5
    assert snap["kb_hit_rate"] == 0.5
    assert snap["verification_unknown_rate"] == pytest.approx(1 / 3)
    assert "Harbor opens" not in json.dumps(snap)


def test_empty_replies_leave_the_rates_unset():
    from kazma_core.tenant_context import tenant_scope

    health = _health()
    with tenant_scope("tenant-empty-phase6"):
        replies = health.health_snapshot()["replies"]
    assert replies["context_complete_share"] is None
    assert replies["kb_hit_rate"] is None
    assert replies["verification_unknown_rate"] is None


def test_stale_poller_pages_once_through_the_catalog_and_recovers(monkeypatch):
    health = _health()
    sent = _capture(monkeypatch)
    _draftable(monkeypatch, True)
    _running(monkeypatch)
    health.record_cycle("mentions", success=True, interval=60)
    previous = health._cycles["mentions"]["last_monotonic"]
    monkeypatch.setattr(health.time, "monotonic", lambda: previous + 121)
    health.health_snapshot()
    health.health_snapshot()
    assert sent == [("x.mentions.stale", "Mention polling is late")]
    health.record_cycle("mentions", success=True, interval=60)
    health.health_snapshot()
    health.health_snapshot()
    assert [item[0] for item in sent].count("x.mentions.recovered") == 1
    assert sent[-1] == ("x.mentions.recovered", "Mention polling is current")


def test_a_stopped_or_disabled_poller_does_not_page(monkeypatch):
    health = _health()
    sent = _capture(monkeypatch)
    _draftable(monkeypatch, False)
    _running(monkeypatch)
    health.record_cycle("mentions", success=True, interval=60)
    previous = health._cycles["mentions"]["last_monotonic"]
    monkeypatch.setattr(health.time, "monotonic", lambda: previous + 500)
    health.health_snapshot()
    assert sent == []


def test_a_second_refusal_pages_and_a_rate_limit_does_not(monkeypatch):
    health = _health()
    sent = _capture(monkeypatch)
    health.record_cycle("mentions", success=False, interval=60, http_status=401)
    health.record_cycle(
        "mentions", success=False, interval=60, error="HTTP 429",
        rate_limited=True, http_status=429,
    )
    assert sent == []
    health.record_cycle("mentions", success=False, interval=60, http_status=403)
    health.record_cycle("mentions", success=False, interval=60, http_status=401)
    assert sent == [("x.mentions.refused", "X refused mention polling")]
    health.record_cycle("mentions", success=True, interval=60)
    health.record_cycle("mentions", success=True, interval=60)
    assert [item[0] for item in sent].count("x.mentions.recovered") == 1


def test_the_three_failure_notice_stays_and_there_is_no_second_notifier():
    health = (_ROOT / "kazma-core" / "kazma_core" / "x_api" / "health.py").read_text(encoding="utf-8")
    fire = (_ROOT / "kazma-core" / "kazma_core" / "x_api" / "mentions_fire.py").read_text(encoding="utf-8")
    assert 'alert("x.mentions.stale"' in health
    assert 'alert("x.mentions.refused"' in health
    assert 'alert("x.mentions.recovered"' in health
    assert "enqueue(" in health
    assert "ops_alerts" not in fire
    from kazma_core.observability.alert_catalog import CATALOG

    keys = {entry.key for entry in CATALOG}
    assert {"x.mentions.stale", "x.mentions.refused", "x.mentions.recovered"} <= keys


def test_usage_is_read_until_x_refuses_and_shown_beside_the_local_reservation(monkeypatch):
    import asyncio

    import kazma_core.x_api.mentions_fire as mentions
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.client import XApiError
    from kazma_core.x_api.config import XCredentials

    health = _health()
    calls = {"n": 0}

    class _Client:
        def __init__(self, *_args, **_kwargs):
            pass

        async def verify_credentials(self):
            return {"id": "1", "username": "KazmaAI"}

        async def get_mentions(self, uid, since_id="", start_time=""):
            return [], {}

        async def get_usage(self):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"data": {"project_usage": 12, "project_cap": 100}}
            raise XApiError("refused", status=403)

    class _Xcfg:
        account_id = ""
        credentials = XCredentials("k", "s", "t", "ts")

        def can_post(self):
            return True

    monkeypatch.setattr(mentions, "_identity", None)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _Client)
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _Xcfg())

    async def _once():
        await mentions.poll_once(cfg=SimpleNamespace())

    with tenant_scope("default"):
        asyncio.run(_once())
        shown = health.health_snapshot()["usage"]
    assert calls["n"] == 1
    assert shown["entitled"] is True
    assert shown["project_usage"] == 12
    assert shown["project_cap"] == 100
    assert shown["local_max_daily_reads"] == 500

    async def _refused():
        await mentions.poll_once(cfg=SimpleNamespace())
        await mentions.poll_once(cfg=SimpleNamespace())

    with tenant_scope("default"):
        asyncio.run(_refused())
        hidden = health.health_snapshot()["usage"]
    assert calls["n"] == 2
    assert hidden["entitled"] is False
    assert "project_usage" not in hidden
    assert hidden["local_max_daily_reads"] == 500


def test_get_usage_is_the_tweets_route(monkeypatch):
    import asyncio

    from kazma_core.x_api.client import XClient
    from kazma_core.x_api.config import XCredentials

    seen = {}

    async def fake(method, path, **kwargs):
        seen["method"] = method
        seen["path"] = path
        seen["auth"] = kwargs.get("auth")
        seen["action"] = kwargs.get("audit_action")
        return {"data": {"project_usage": 3, "project_cap": 50}}

    client = XClient(XCredentials("k", "s", "t", "ts"))
    monkeypatch.setattr(client, "_request", fake)
    body = asyncio.run(client.get_usage())
    assert seen["method"] == "GET"
    assert seen["path"].startswith("/2/usage/tweets")
    assert "usage/credits" not in seen["path"]
    assert seen["auth"] == "app"
    assert seen["action"] == "getUsage"
    assert body["data"]["project_cap"] == 50


def test_health_words_exist_in_english_and_arabic():
    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS

    keys = (
        "x_studio.health_stream_connected",
        "x_studio.health_stream_not_entitled",
        "x_studio.health_poll_lag",
        "x_studio.health_poll_interval",
        "x_studio.health_context_complete",
        "x_studio.health_kb_hit_rate",
        "x_studio.health_verification_unknown",
        "x_studio.health_x_usage",
        "x_studio.health_local_reads",
        "x_studio.health_usage_not_entitled",
        "x_studio.health_absent",
    )
    for key in keys:
        row = TRANSLATIONS[key]
        assert row["en"] and row["ar"] and row["en"] != row["ar"]
    html = (_ROOT / "kazma-ui" / "kazma_ui" / "templates" / "x_studio.html").read_text(encoding="utf-8")
    js = (_ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "x_studio.js").read_text(encoding="utf-8")
    assert "streamWord(health.stream)" in html
    assert "x_studio.health_poll_lag" in html
    assert "x_studio.health_poll_interval" in html
    assert "x_studio.health_context_complete" in html
    assert "x_studio.health_kb_hit_rate" in html
    assert "x_studio.health_verification_unknown" in html
    assert "x_studio.health_local_reads" in html
    assert "usageWord(" in js
    guide = (_ROOT / "docs" / "docs" / "guide" / "x-auto-reply.md").read_text(encoding="utf-8")
    assert "how late the last successful mention poll is" in guide
    assert "current mention wait" in guide
    assert "تعرض صحة التشغيل تأخر آخر قراءة ناجحة للإشارات" in guide
    assert "الانتظار الحالي لمراقبة الإشارات" in guide
