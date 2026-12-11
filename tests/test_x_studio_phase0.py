"""Phase 0: the refreshed catalog, the entitlement probe, and the skip
histogram. Reply behaviour is unchanged. Each rule has a planted violation.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from kazma_core.x_api import operations as ops
from kazma_core.x_api.acceptance import BAR, BEHAVIORS, INFORMATIVE_MISS_EN
from kazma_core.x_api.client import XApiError
from kazma_core.x_api.config import XConfig, XCredentials

ROOT = Path(__file__).resolve().parents[1]

_DRAFT_FILES = (
    "kazma-core/kazma_core/x_api/publication_service.py",
    "kazma-core/kazma_core/x_api/post_drafting.py",
    "kazma-core/kazma_core/x_api/booking.py",
)
_CLIENTS = (
    ("kazma-core/kazma_core/x_api/mentions_fire.py", "XClient(xcfg.credentials)"),
    ("kazma-core/kazma_core/x_api/publication_service.py", "XClient(cfg.credentials)"),
    ("kazma-skills/kazma_skills/native/x_publisher/tools.py", "XClient(cfg.credentials)"),
)


def _cfg(account_id: str = "123") -> XConfig:
    return XConfig(
        enabled=True, handle="@kazma", credentials=XCredentials("k", "ks", "t", "ts"),
        max_posts_per_day=8, max_posts_per_month=80, max_mentions=2, max_cashtags=1,
        max_hashtags=4, max_chars=280, duplicate_window_days=30, kill_switch=False,
        account_id=account_id,
    )


def _mentions_posts_drafts(text: str) -> bool:
    return "/2/posts/drafts" in text


def _client_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if "XClient(" in line]


def _reserve_sites(tree: Path) -> list[str]:
    found = []
    for path in tree.rglob("*.py"):
        if any(part in {"tests", ".venv", "node_modules"} for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "reserve_read(" in text or "_reserve_read(" in text:
            found.append(path.relative_to(tree).as_posix())
    return sorted(found)


def _imports_httpx(source: str) -> bool:
    return "httpx" in source


class _FakeClient:
    calls: list[str] = []
    codes: dict[str, int] = {}

    def __init__(self, credentials=None) -> None:
        self.credentials = credentials

    async def request_operation(self, call, auth: str = ""):
        _FakeClient.calls.append(call.operation.id)
        code = _FakeClient.codes[call.operation.id]
        if code == 200:
            return {"data": ["SECRET-BODY"]}
        raise XApiError("leaked detail SECRET-BODY", status=code)


def _patch_probe(monkeypatch, *, auth: dict[str, bool], account_id: str = "123") -> dict:
    from kazma_core.x_api import entitlement

    stored: dict = {}
    _FakeClient.calls = []
    monkeypatch.setattr("kazma_core.x_api.config.get_x_config", lambda: _cfg(account_id))
    monkeypatch.setattr("kazma_core.x_api.auth_tokens.available_auth", lambda: auth)
    monkeypatch.setattr("kazma_core.x_api.client.XClient", _FakeClient)
    monkeypatch.setattr(entitlement, "_store", lambda result: stored.update(result=result))
    return stored


def test_studio_drafts_do_not_call_posts_drafts():
    assert ops.operation("createPostDraft").path == "/2/posts/drafts"
    for rel in _DRAFT_FILES:
        assert not _mentions_posts_drafts((ROOT / rel).read_text(encoding="utf-8")), rel


def test_negative_control_a_planted_posts_drafts_path_is_caught():
    assert _mentions_posts_drafts("POST /2/posts/drafts")
    assert not _mentions_posts_drafts("publish_x_post")


def test_poller_publisher_and_tools_share_one_credential():
    for rel, needle in _CLIENTS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert any(needle in line for line in _client_lines(text)), rel


def test_negative_control_a_split_client_is_visible():
    planted = "client = XClient(other_credentials)\n"
    assert _client_lines(planted) == ["client = XClient(other_credentials)"]


def test_only_the_x_client_reserves_a_read():
    assert _reserve_sites(ROOT) == [
        "kazma-core/kazma_core/x_api/ai_budget.py",
        "kazma-core/kazma_core/x_api/client.py",
    ]


def test_negative_control_a_second_reserve_is_found(tmp_path):
    (tmp_path / "extra.py").write_text("def sneak():\n    reserve_read()\n", encoding="utf-8")
    assert _reserve_sites(tmp_path) == ["extra.py"]


def test_the_probe_does_not_import_httpx():
    source = (ROOT / "kazma-core/kazma_core/x_api/entitlement.py").read_text(encoding="utf-8")
    assert "request_operation" in source
    assert "reserve_read" not in source
    assert not _imports_httpx(source)


def test_negative_control_a_planted_httpx_import_is_caught():
    assert _imports_httpx("import httpx\n")
    assert not _imports_httpx("from kazma_core.x_api.client import XClient\n")


def test_the_acceptance_bar_names_the_four_behaviors_in_both_languages():
    text = " ".join(BAR).lower()
    assert BEHAVIORS == ("support", "against", "objective", "informative")
    for word in BEHAVIORS:
        assert word in text
    from kazma_ui.i18n.catalog.x_studio import TRANSLATIONS

    assert INFORMATIVE_MISS_EN == "The answer is not in the selected notes."
    miss = TRANSLATIONS["x_studio.informative_miss"]
    assert miss["en"] == INFORMATIVE_MISS_EN
    assert miss["ar"] == "الجواب ليس في الملاحظات المحددة."
    assert "iran" not in text and "usa" not in text


def test_probe_classifies_200_403_429_and_stores_no_body(monkeypatch):
    from kazma_core.x_api.entitlement import run_probe

    _FakeClient.codes = {"getUsersMentions": 200, "searchPostsRecent": 403, "getRules": 429}
    stored = _patch_probe(monkeypatch, auth={"user": True, "oauth2": False, "app": True})
    result = asyncio.run(run_probe())
    assert _FakeClient.calls == ["getUsersMentions", "searchPostsRecent", "getRules"]
    assert result["mentions"] == "allowed"
    assert result["recent_search"] == "403"
    assert result["stream_rules"] == "429"
    assert "SECRET-BODY" not in json.dumps(stored)
    assert set(stored["result"]) == {"measured_at", "mentions", "recent_search", "stream_rules"}


def test_probe_records_error_for_any_other_status(monkeypatch):
    from kazma_core.x_api.entitlement import run_probe

    _FakeClient.codes = {"getUsersMentions": 401, "searchPostsRecent": 500, "getRules": 503}
    _patch_probe(monkeypatch, auth={"user": True, "oauth2": False, "app": True})
    result = asyncio.run(run_probe())
    assert result["mentions"] == result["recent_search"] == result["stream_rules"] == "error"


def test_probe_spends_no_read_without_auth_or_a_digit_account(monkeypatch):
    from kazma_core.x_api.entitlement import run_probe

    _FakeClient.codes = {"getUsersMentions": 200, "searchPostsRecent": 200, "getRules": 200}
    _patch_probe(monkeypatch, auth={"user": False, "oauth2": False, "app": False})
    blind = asyncio.run(run_probe())
    assert _FakeClient.calls == []
    assert blind["mentions"] == blind["recent_search"] == blind["stream_rules"] == "error"

    _patch_probe(monkeypatch, auth={"user": True, "oauth2": False, "app": True}, account_id="not-digits")
    named = asyncio.run(run_probe())
    assert _FakeClient.calls == ["searchPostsRecent", "getRules"]
    assert named["mentions"] == "error"
    assert named["recent_search"] == "allowed"


def test_entitlements_validate_as_runtime_and_reject_a_plan_name():
    from kazma_core.settings_restore import RUNTIME, classify
    from kazma_core.settings_scope import SPACE, _scope_of_key
    from kazma_core.settings_validation import SettingRejected, validate_setting

    good = {"measured_at": 1.0, "mentions": "allowed", "recent_search": "403", "stream_rules": "not_run"}
    value, category = validate_setting("connectors.x.entitlements", good)
    assert category == "connectors" and value["recent_search"] == "403"
    assert classify("connectors.x.entitlements") == RUNTIME
    assert classify("tenant.space-a.connectors.x.entitlements") == RUNTIME
    assert _scope_of_key("connectors.x.entitlements") == SPACE
    with pytest.raises(SettingRejected):
        validate_setting("connectors.x.entitlements", {**good, "mentions": "basic"})
    with pytest.raises(SettingRejected):
        validate_setting("connectors.x.entitlements", {**good, "plan": "pro"})
