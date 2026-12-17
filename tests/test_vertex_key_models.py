"""Google Agent Platform: the models a row lists, is checked and called with.

The owner's first real row (2026-12-01) was at ``us-central1`` with four
models ticked, ``gemini-2.0-flash`` first. The check sent that one, Google
answered 404, and the check said "not available in this location; try
global" -- but ``gemini-2.0-flash`` is 404 at global as well (retired),
while the row's other models answered. Measured that day on the
OpenAI-compatible address: the 3.x models answer at ``global`` only,
``gemini-2.5-flash-lite`` at both.

Each test here fails on 03d12af67: a row without a location called at
``us-central1``, one list for every location (``gemini-2.0-flash`` in it),
the first ticked model checked whatever it was, and a 404 that named no
model and never looked at ``global``.

Every key is planted; nothing reads a ``.env`` or the network.
"""

from __future__ import annotations

import json
import os

import httpx
import pytest
from kazma_core.llm_provider import LLMProvider
from kazma_core.providers import GOOGLE_API_KEY_HEADER

PLANTED = "AQ." + "mOdel" + "Rq5t" * 6
PROJECT = "my-project-123"

_OK = {
    "choices": [{"message": {"content": "ok-answer"}, "finish_reason": "stop"}],
    "model": "google/gemini-2.5-flash",
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def _plant(monkeypatch) -> None:
    monkeypatch.setenv("VERTEX_API_KEY", PLANTED)
    monkeypatch.setenv("VERTEX_PROJECT_ID", PROJECT)
    monkeypatch.setenv("VERTEX_LOCATION", "global")


@pytest.fixture(autouse=True)
def _planted_vertex_env(monkeypatch):
    """Replace any real ``VERTEX_*`` values before a test can read them."""
    _plant(monkeypatch)
    monkeypatch.setattr(LLMProvider, "_known_models_for", staticmethod(lambda _url: set()))


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_core.model_registry import ModelRegistry

    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    _plant(monkeypatch)
    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    set_config_store(store)
    yield ModelRegistry(store)
    store.close()


@pytest.fixture
def api(registry, monkeypatch):
    """The providers' own routes over the same registry."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import providers

    monkeypatch.setattr("kazma_core.model_registry._registry", registry)
    app = FastAPI()
    app.include_router(providers.create_providers_router(registry.config_store))
    return TestClient(app)


def _row(location: str | None = "us-central1", **extra) -> dict:
    row = {"name": "vertex_key", "preset": "vertex_key", "project_id": PROJECT,
           "api_key": PLANTED, "enabled": True, **extra}
    if location is not None:
        row["location"] = location
    return row


def _quiet_retries(monkeypatch) -> None:
    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("kazma_core.llm_provider.asyncio.sleep", _no_sleep)


def _stub_by_host(monkeypatch, answers: dict[str, int], seen: list, said: list | None = None) -> None:
    """Google, stubbed: the status each host answers (``global`` is
    ``aiplatform.googleapis.com``, a region ``<region>-aiplatform...``).
    A failure's body carries the planted key, as a provider's error text
    may; *said* collects each body sent back."""
    real = httpx.AsyncClient

    def factory(**kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            host = request.url.host
            where = "global" if host == "aiplatform.googleapis.com" else host.split("-aiplatform")[0]
            status = answers.get(where, 500)
            body = _OK if status == 200 else {"error": {"code": status, "message": "not found " + PLANTED}}
            if said is not None:
                said.append(json.dumps(body))
            return httpx.Response(status, json=body)

        kwargs = dict(kwargs)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(**kwargs)

    monkeypatch.setattr("kazma_core.llm_provider.httpx.AsyncClient", factory)


def _sent_model(request: httpx.Request) -> str:
    return str(json.loads(request.content.decode("utf-8")).get("model") or "")


# ── the location a row is called at ────────────────────────────────────────


def test_a_row_without_a_location_is_called_at_global(registry) -> None:
    """``normalize_provider_entry`` gave every row without a location
    ``us-central1`` (Vertex AI's default): an Agent Platform row was shown,
    re-saved and called there."""
    from kazma_core.providers import vertex_key_call

    registry.upsert_provider(_row(location=None))
    stored = registry.get_provider("vertex_key") or {}
    assert stored["location"] == "global"
    call = vertex_key_call(stored)
    assert call.base_url.startswith("https://aiplatform.googleapis.com/")
    assert "/locations/global/" in call.base_url
    client = registry.get_client_by_provider("vertex_key")
    assert client is not None and "/locations/global/" in str(client.config.base_url)
    # Control: Vertex AI through Application Default Credentials keeps its
    # long-standing default, and a typed region is kept.
    registry.upsert_provider({"name": "google", "preset": "google", "google_mode": "vertex_ai",
                              "project_id": PROJECT})
    assert (registry.get_provider("google") or {})["location"] == "us-central1"
    registry.upsert_provider(_row(location="us-central1"))
    assert (registry.get_provider("vertex_key") or {})["location"] == "us-central1"


def test_a_saved_agent_platform_row_without_a_location_is_global(api, registry) -> None:
    """The save route: a new row posted with no location is at global."""
    answer = api.post("/api/providers", json={
        "name": "vertex_key", "preset": "vertex_key", "project_id": PROJECT,
        "api_key": PLANTED, "create": True,
    })
    assert answer.status_code == 200, answer.text
    assert (registry.get_provider("vertex_key") or {})["location"] == "global"
    assert PLANTED not in answer.text


# ── the list ───────────────────────────────────────────────────────────────


def test_the_list_is_what_the_location_serves() -> None:
    from kazma_core.providers import (
        GEMINI_MODELS,
        vertex_key_default_model,
        vertex_key_models,
        _vertex_key_needs_global,
        _vertex_key_starter_models,
    )

    at_global = vertex_key_models("global")
    in_region = vertex_key_models("us-central1")
    assert "google/gemini-2.0-flash" not in at_global + in_region
    assert at_global[:3] == ["google/gemini-3.8-flash", "google/gemini-3.1-flash-lite",
                             "google/gemini-2.5-flash-lite"]
    assert vertex_key_models("") == at_global
    assert "google/gemini-3.1-flash-lite" not in in_region
    assert "google/gemini-3.8-flash" not in in_region
    assert in_region[0] == "google/gemini-2.5-flash-lite"
    assert _vertex_key_starter_models("global") == at_global[:3]
    assert _vertex_key_starter_models("europe-west4") == ["google/gemini-2.5-flash-lite"]
    assert vertex_key_default_model("global") == "google/gemini-3.8-flash"
    assert vertex_key_default_model("us-central1") == "google/gemini-2.5-flash-lite"
    assert _vertex_key_needs_global("gemini-3.8-flash") and not _vertex_key_needs_global("gemini-2.5-pro")
    # The Application Default Credentials list, one region's, holds no model
    # that region answers 404 for.
    assert {f"google/{m}" for m in GEMINI_MODELS} == set(in_region)


def test_the_preset_starts_with_its_default_and_the_cheap_models() -> None:
    from kazma_core.providers import catalog, default_model_for

    entry = next(p for p in catalog() if p["id"] == "vertex_key")
    assert entry["starter_models"] == ["google/gemini-3.8-flash", "google/gemini-3.1-flash-lite",
                                       "google/gemini-2.5-flash-lite"]
    assert default_model_for("vertex_key") == "google/gemini-3.8-flash"
    # Control: another preset has no starters (every model of a short list
    # is ticked, as before).
    assert "starter_models" not in next(p for p in catalog() if p["id"] == "deepseek")


@pytest.mark.asyncio
async def test_discovery_lists_what_the_rows_location_serves(registry) -> None:
    regional = await registry.discover("vertex_key", candidate=_row("us-central1"))
    assert regional.ok and "google/gemini-3.8-flash" not in regional.models
    assert "google/gemini-2.5-flash-lite" in regional.models
    at_global = await registry.discover("vertex_key", candidate=_row("global"))
    assert "google/gemini-3.8-flash" in at_global.models
    assert "google/gemini-2.0-flash" not in regional.models + at_global.models


# ── the model the check tries ──────────────────────────────────────────────


def test_the_check_tries_a_model_the_row_serves_not_the_first_ticked(registry) -> None:
    """The owner's row: us-central1, gemini-2.0-flash ticked first."""
    registry.upsert_provider(_row("us-central1"))
    registry.set_selected_models("vertex_key", [
        "gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"])
    assert registry.probe_model_for("vertex_key") == "gemini-2.5-flash"
    # A 3.x model chosen first is skipped in a region...
    registry.set_selected_models("vertex_key", ["google/gemini-3.8-flash", "google/gemini-2.5-pro"])
    assert registry.probe_model_for("vertex_key") == "google/gemini-2.5-pro"
    # ...and is the one tried at global.
    registry.upsert_provider(_row("global"))
    assert registry.probe_model_for("vertex_key") == "google/gemini-3.8-flash"
    # Nothing chosen is served: the location's default, never the retired one.
    registry.set_selected_models("vertex_key", ["gemini-2.0-flash"])
    assert registry.probe_model_for("vertex_key") == "google/gemini-3.8-flash"
    # Control: any other provider keeps its first ticked model as it is.
    registry.upsert_provider({"name": "deepseek", "base_url": "https://api.deepseek.com/v1", "api_key": "k"})
    registry.set_selected_models("deepseek", ["gemini-2.0-flash"])
    assert registry.probe_model_for("deepseek") == "gemini-2.0-flash"


def test_the_check_tries_the_model_chat_uses(registry) -> None:
    """The active model, when it is this row's, is what chat sends it."""
    registry.upsert_provider(_row("global", models=["google/gemini-2.5-pro"]))
    registry.set_selected_models("vertex_key", ["google/gemini-3.1-flash-lite", "google/gemini-2.5-pro"])
    registry._active_provider, registry._active_model = "vertex_key", "google/gemini-2.5-pro"
    assert registry.probe_model_for("vertex_key") == "google/gemini-2.5-pro"
    # Control: an active model of another provider is not this row's.
    registry._active_provider, registry._active_model = "deepseek", "deepseek-chat"
    assert registry.probe_model_for("vertex_key") == "google/gemini-3.1-flash-lite"


def test_the_saved_rows_test_sends_a_model_it_serves(api, registry, monkeypatch) -> None:
    """End to end: Test on the owner's row sends gemini-2.5-flash, not
    gemini-2.0-flash, and says it answered."""
    registry.upsert_provider(_row("us-central1"))
    registry.set_selected_models("vertex_key", [
        "gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"])
    seen: list[httpx.Request] = []
    _stub_by_host(monkeypatch, {"us-central1": 200}, seen)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    answer = api.post("/api/providers/vertex_key/test", json={})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert data["success"] is True, data
    assert [_sent_model(r) for r in seen] == ["google/gemini-2.5-flash"]
    assert seen[0].url.host == "us-central1-aiplatform.googleapis.com"
    assert data["chat_model"] == "google/gemini-2.5-flash"
    assert PLANTED not in answer.text


# ── a 404, said ────────────────────────────────────────────────────────────


def _words(code: str, result: dict) -> tuple[str, str]:
    from kazma_ui.i18n import t

    filled = {"model": result.get("model") or "", "location": result.get("location") or "",
              "project": result.get("project") or ""}
    return (t(f"settings.provider_check.{code}", "en", **filled),
            t(f"settings.provider_check.{code}", "ar", **filled))


_404_CASES = [
    # (row location, what global answers, code, global_check, calls)
    ("us-central1", 200, "agent_model_location", "answered", 2),
    ("us-central1", 404, "agent_model_nowhere", "not_found", 2),
    ("us-central1", 401, "agent_model_unchecked", "failed", 2),
    ("global", None, "agent_model_unknown", None, 1),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("location", "at_global", "code", "global_check", "calls"), _404_CASES)
async def test_a_404_names_the_model_and_what_global_said(
    monkeypatch, location, at_global, code, global_check, calls,
) -> None:
    from kazma_core.provider_check import check_model

    answers = {location: 404}
    if at_global is not None:
        answers["global"] = at_global
    seen: list[httpx.Request] = []
    said: list[str] = []
    _stub_by_host(monkeypatch, answers, seen, said)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    entry = _row(location)
    before = dict(entry)
    model = "gemini-3.8-flash" if at_global == 200 else "gemini-2.0-flash"
    result = await check_model(entry, model)

    shown = "google/" + model
    assert result["ok"] is False and result["reachable"] is True
    assert result["error_code"] == code
    assert result["model"] == shown
    assert result["location"] == location
    assert result.get("global_check") == global_check
    english, arabic = _words(code, result)
    assert result["error"] == english
    assert shown in english and shown in arabic
    if location != "global":
        assert location in english and location in arabic
    assert arabic != english
    assert not any("؀" <= c <= "ۿ" for c in english)
    assert any("؀" <= c <= "ۿ" for c in arabic)
    # Tried once where the row is, then once at global -- the same model,
    # key and project; never more, and the row is not switched.
    assert len(seen) == calls
    assert all(_sent_model(r) == shown for r in seen)
    assert seen[0].url.host == ("aiplatform.googleapis.com" if location == "global"
                                else f"{location}-aiplatform.googleapis.com")
    if calls == 2:
        assert seen[1].url.host == "aiplatform.googleapis.com"
        assert "/locations/global/" in str(seen[1].url)
    assert all(r.headers[GOOGLE_API_KEY_HEADER] == PLANTED for r in seen)
    assert entry == before
    assert PLANTED not in english + arabic + json.dumps(result)
    # Control: Google's answer the sentence replaces did hold the key.
    assert PLANTED in said[0]


@pytest.mark.asyncio
async def test_a_model_that_answers_is_not_checked_again(monkeypatch) -> None:
    from kazma_core.provider_check import check_model

    seen: list[httpx.Request] = []
    answers = {"us-central1": 200}
    _stub_by_host(monkeypatch, answers, seen)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    result = await check_model(_row("us-central1"), "gemini-2.5-flash-lite")
    assert result["ok"] is True and len(seen) == 1
    # Control: the same stub, answering 404 in the region, is asked again
    # at global (the handler reads *answers* at each call).
    seen.clear()
    answers.update({"us-central1": 404, "global": 404})
    failed = await check_model(_row("us-central1"), "gemini-2.5-flash-lite")
    assert failed["ok"] is False and len(seen) == 2


@pytest.mark.asyncio
async def test_the_try_at_global_sends_the_key_the_first_call_sent(monkeypatch) -> None:
    """The saved row's Test hands the check an entry with no key in it (the
    owner's ``VERTEX_API_KEY`` fills the call). The try at global was built
    from that entry and no address: the key became ``not-needed``, no
    request left, and the answer said "could not be checked at global"
    whatever Google would have said (review of 4aaef44d1)."""
    from kazma_core.provider_check import check_model

    seen: list[httpx.Request] = []
    _stub_by_host(monkeypatch, {"us-central1": 404, "global": 200}, seen)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    keyless = {k: v for k, v in _row("us-central1").items() if k != "api_key"}
    result = await check_model(keyless, "gemini-3.8-flash")
    assert result["global_check"] == "answered" and result["error_code"] == "agent_model_location"
    assert [r.url.host for r in seen] == ["us-central1-aiplatform.googleapis.com", "aiplatform.googleapis.com"]
    assert all(r.headers[GOOGLE_API_KEY_HEADER] == PLANTED for r in seen)
    assert "api_key" not in keyless
    # Control: with no key anywhere, nothing is sent at all.
    monkeypatch.delenv("VERTEX_API_KEY")
    seen.clear()
    nothing = await check_model(keyless, "gemini-3.8-flash")
    assert nothing["ok"] is False and seen == []


def test_every_404_code_has_both_languages_and_its_blanks() -> None:
    from kazma_ui.i18n import t

    for code, blanks in (
        ("agent_model_location", ("{model}", "{location}")),
        ("agent_model_nowhere", ("{model}", "{location}")),
        ("agent_model_unchecked", ("{model}", "{location}")),
        ("agent_model_unknown", ("{model}",)),
    ):
        key = f"settings.provider_check.{code}"
        english, arabic = t(key, "en"), t(key, "ar")
        assert english != key and arabic != key and english != arabic
        for blank in blanks:
            assert blank in english and blank in arabic, (code, blank)
    # Control: an unknown code is not worded (t answers the key itself).
    assert t("settings.provider_check.agent_model_nowhere_x", "en") == "settings.provider_check.agent_model_nowhere_x"


# ── every reader of a row's models: offered only what the row serves ──────


def test_the_dropdowns_leave_out_what_the_location_does_not_serve(registry) -> None:
    """``get_visible_models`` feeds the dropdowns, the first-model picks and
    the backup: a regional row's 3.x model and a retired one are not
    offered, and stay chosen (nothing switched)."""
    from kazma_core.runtime.model_switch import _first_model_for

    chosen = ["google/gemini-3.8-flash", "gemini-2.0-flash", "google/gemini-2.5-pro", "google/gemini-4.0-pro"]
    registry.upsert_provider(_row("us-central1"))
    registry.set_selected_models("vertex_key", chosen)
    assert registry.get_visible_models("vertex_key") == ["google/gemini-2.5-pro", "google/gemini-4.0-pro"]
    assert registry.get_selected_models("vertex_key") == chosen
    assert _first_model_for(registry, "vertex_key") == "google/gemini-2.5-pro"
    # A model Kazma's list has no word on (typed by hand) is offered: Google says.
    registry.set_selected_models("vertex_key", ["google/gemini-4.0-pro"])
    assert registry.probe_model_for("vertex_key") == "google/gemini-4.0-pro"
    # At global the 3.x model is offered again.
    registry.upsert_provider(_row("global"))
    registry.set_selected_models("vertex_key", chosen)
    assert registry.get_visible_models("vertex_key")[0] == "google/gemini-3.8-flash"
    # Control: another provider's list is never filtered by Agent Platform's.
    registry.upsert_provider({"name": "deepseek", "base_url": "https://api.deepseek.com/v1", "api_key": "k"})
    registry.set_selected_models("deepseek", chosen)
    assert registry.get_visible_models("deepseek") == chosen


def test_the_fallbacks_offer_only_what_the_location_serves(registry, monkeypatch) -> None:
    """Nothing chosen is served (``gemini-2.0-flash`` ticked), so the
    readers fall back to the row's own list: at ``us-central1`` they were
    handed ``gemini-3.8-flash`` from it (review of 4aaef44d1)."""
    from kazma_core.models.options import model_options
    from kazma_core.runtime.model_switch import _first_model_for
    from kazma_core.settings.model_registry import UniversalModelRegistry

    monkeypatch.setattr("kazma_core.model_registry._registry", registry)  # get_models reads it

    registry.upsert_provider(_row("us-central1", models=["google/gemini-3.8-flash"]))
    registry.set_selected_models("vertex_key", ["gemini-2.0-flash"])
    registry._discovered_models["vertex_key"] = ["google/gemini-3.8-flash"]
    assert registry.get_visible_models("vertex_key") == []

    def offered() -> list[str]:
        return [o["model"] for o in model_options(registry, details=False)["options"] if o["provider"] == "vertex_key"]

    def flat() -> list[str]:
        return [m["name"] for m in UniversalModelRegistry.get_models() if m.get("provider") == "vertex_key"]

    assert offered() == []
    assert flat() == []
    # The picks end at the row's location's default, not the preset's
    # (gemini-3.1-flash-lite answers at global alone).
    assert _first_model_for(registry, "vertex_key") == "google/gemini-2.5-flash-lite"
    first = registry._first_ready_provider()
    assert first is not None and first[0] == "vertex_key"
    assert first[3] == "google/gemini-2.5-flash-lite"
    # Control: the same row at global offers that model from its own list.
    registry.upsert_provider(_row("global", models=["google/gemini-3.8-flash"]))
    assert offered() == ["google/gemini-3.8-flash"]
    assert _first_model_for(registry, "vertex_key") == "google/gemini-3.8-flash"
    assert flat() == ["google/gemini-3.8-flash"]
    assert registry._first_ready_provider()[3] == "google/gemini-3.8-flash"


# ── the active model: checked as chat sends it, kept in the pickers ───────


def _active_3x_in_a_region(registry) -> None:
    """The reviewer's row: ``us-central1``, ``gemini-3.8-flash`` active
    (chosen at global, then the location changed)."""
    registry.upsert_provider(_row("us-central1"))
    registry.set_selected_models("vertex_key", ["google/gemini-3.8-flash", "google/gemini-2.5-pro"])
    registry._active_provider, registry._active_model = "vertex_key", "google/gemini-3.8-flash"


def test_the_check_sends_the_active_model_chat_sends(registry) -> None:
    """Chat sends the active model whatever the location serves, so the
    check does: it answered "Connected" on ``gemini-2.5-pro`` while chat
    got a 404 on ``gemini-3.8-flash``."""
    _active_3x_in_a_region(registry)
    assert registry.probe_model_for("vertex_key") == "google/gemini-3.8-flash"
    client = registry.get_client_by_provider("vertex_key")
    assert client is not None and client.config.model == registry.probe_model_for("vertex_key")
    # Control: with no active model of this row, a chosen one it serves.
    registry._active_provider, registry._active_model = "deepseek", "deepseek-chat"
    assert registry.probe_model_for("vertex_key") == "google/gemini-2.5-pro"


def test_the_saved_rows_test_says_the_active_model_needs_global(api, registry, monkeypatch) -> None:
    """End to end: Test sends ``gemini-3.8-flash`` to ``us-central1``,
    Google answers 404 there and 200 at global, and the answer names the
    model and the location in both languages. Not healthy."""
    _active_3x_in_a_region(registry)
    seen: list[httpx.Request] = []
    _stub_by_host(monkeypatch, {"us-central1": 404, "global": 200}, seen)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    answer = api.post("/api/providers/vertex_key/test", json={})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert data["success"] is False, data
    assert data["error_code"] == "agent_model_location", data
    assert data["chat_model"] == "google/gemini-3.8-flash"
    assert data["location"] == "us-central1" and data["global_check"] == "answered"
    assert [_sent_model(r) for r in seen] == ["google/gemini-3.8-flash"] * 2
    english, arabic = _words("agent_model_location", {**data, "model": data["chat_model"]})
    assert "google/gemini-3.8-flash" in english and "us-central1" in english
    assert "google/gemini-3.8-flash" in arabic and "us-central1" in arabic
    assert str((registry.get_provider("vertex_key") or {}).get("health") or "") != "healthy"
    assert (registry.get_provider("vertex_key") or {}).get("location") == "us-central1"
    assert PLANTED not in answer.text


def test_the_pickers_keep_the_active_model_marked(registry, monkeypatch) -> None:
    from kazma_core.models.options import model_options

    _active_3x_in_a_region(registry)
    listed = model_options(registry, details=False)
    ours = [o for o in listed["options"] if o["provider"] == "vertex_key"]
    assert listed["default"] == "vertex_key:google/gemini-3.8-flash"
    assert listed["default"] in {o["ref"] for o in listed["options"]}
    assert [(o["model"], o["served"]) for o in ours] == [
        ("google/gemini-2.5-pro", True), ("google/gemini-3.8-flash", False)]
    # Control: at global it is served, listed once, unmarked.
    registry.upsert_provider(_row("global"))
    ours = [o for o in model_options(registry, details=False)["options"] if o["provider"] == "vertex_key"]
    assert [(o["model"], o["served"]) for o in ours] == [
        ("google/gemini-3.8-flash", True), ("google/gemini-2.5-pro", True)]
    # Control: an active model of another provider adds nothing here.
    registry.upsert_provider(_row("us-central1"))
    registry._active_provider, registry._active_model = "deepseek", "deepseek-chat"
    ours = [o for o in model_options(registry, details=False)["options"] if o["provider"] == "vertex_key"]
    assert [o["model"] for o in ours] == ["google/gemini-2.5-pro"] and all(o["served"] for o in ours)


def test_the_mark_is_worded_in_both_languages_on_every_page() -> None:
    from pathlib import Path

    from kazma_ui.i18n import t

    key = "common.ui.model_not_served_here"
    english, arabic = t(key, "en"), t(key, "ar")
    assert english != key and arabic != key and english != arabic
    assert any("؀" <= c <= "ۿ" for c in arabic)
    root = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui"
    chat_js = (root / "static" / "js" / "chat.js").read_text(encoding="utf-8")
    chat_html = (root / "templates" / "chat.html").read_text(encoding="utf-8")
    sidebar_js = (root / "static" / "js" / "modules" / "components.js").read_text(encoding="utf-8")
    hub_js = (root / "static" / "js" / "settings_hub.js").read_text(encoding="utf-8")
    settings_html = (root / "templates" / "settings.html").read_text(encoding="utf-8")
    assert "o.served === false" in chat_js and "ti('model_not_served_mark'" in chat_js
    assert f"model_not_served_mark: {{{{ t('{key}') | tojson }}}}" in chat_html
    # The sidebar lists no models (one picker, in the composer): nothing to mark.
    assert "/api/models/options" not in sidebar_js
    assert key in hub_js and 'x-text="modelOptionLabel(m)"' in settings_html


def test_a_row_is_called_at_its_own_location_never_vertex_location(monkeypatch) -> None:
    """Every row is saved and read with a location, so ``VERTEX_LOCATION``
    filling a blank one was never reached for a row, and the pages said it
    was. A row is called at its own location, ``global`` when blank; the
    bench scripts still read it."""
    from kazma_core.providers import vertex_key_call, vertex_key_from_environment

    monkeypatch.setenv("VERTEX_LOCATION", "europe-west1")
    blank = vertex_key_call({"preset": "vertex_key", "project_id": PROJECT, "api_key": PLANTED})
    assert blank.location == "global" and "/locations/global/" in blank.base_url
    assert "location" not in blank.from_environment
    regional = vertex_key_call(_row("us-central1"))
    assert regional.location == "us-central1"
    # Control: the variable is set and read -- by the bench's reader.
    assert vertex_key_from_environment()[2] == "europe-west1"


# ── the gate: every reader of a row's models ───────────────────────────────

_SHOWS = "keeps, rewrites or shows the row's list; picks no model to call"
_OWNER = "finds the row that owns a model chosen elsewhere"
_KIND = "judges the row's kind (speech or chat) from its list"
_OTHER = "reads no provider row (kazma.yaml, a server's answer, the picker's list, an X decision)"

#: The functions that read a row's chosen, listed or discovered models and
#: do not ask ``row_serves``, with what they do instead. Every other reader
#: asks it (or reads ``get_visible_models`` / ``model_options``, which do).
_DECLARED: dict[tuple[str, str], str] = {
    ("kazma-cli/kazma_cli/banner.py", "show_status"): _OTHER,
    ("kazma-cli/kazma_cli/banner.py", "check_config"): _OTHER,
    ("kazma-cli/kazma_cli/completions.py", "list_available_models"): _SHOWS,
    ("kazma-core/kazma_core/agent_runner.py", "load_config"): _OTHER,
    ("kazma-core/kazma_core/documents/parser_worker.py", "execute"): _OTHER,
    # Kazma's price list and a reading for it: priced models, no provider row.
    ("kazma-core/kazma_core/model_prices.py", "parse_price_list"): _OTHER,
    ("scripts/model_prices.py", "__init__"): _OTHER,
    ("kazma-core/kazma_core/model_registry.py", "__init__"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "find_provider_for_model"): _OWNER,
    ("kazma-core/kazma_core/model_registry.py", "discover"): _SHOWS,
    # discover's no-address branch, split out (the debt ratchet): it keeps
    # what AI Studio or the built-in list answers, as discover does.
    ("kazma-core/kazma_core/model_registry.py", "_discover_without_address"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "keep"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "_typed_models"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "_prune_stale_selected_models"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "remove_provider_model"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "clear_discovered_models"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "_deserialize"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "serialize"): _SHOWS,
    ("kazma-core/kazma_core/model_registry.py", "upsert_provider"): _SHOWS,
    ("kazma-core/kazma_core/model_registry_store.py", "normalize_provider_entry"): _SHOWS,
    ("kazma-core/kazma_core/models/discovery.py", "discover_ollama_models"): _OTHER,
    ("kazma-core/kazma_core/models/discovery.py", "check_ollama_health"): _OTHER,
    ("kazma-core/kazma_core/models/modality.py", "row_is_speech"): _KIND,
    ("kazma-core/kazma_core/models/options.py", "model_options"): _KIND,
    ("kazma-core/kazma_core/models/router.py", "from_config"): _OTHER,
    ("kazma-core/kazma_core/provider_health.py", "_checkable"): _KIND,
    ("kazma-core/kazma_core/provider_setup.py", "_rank"): _SHOWS,
    ("kazma-core/kazma_core/provider_setup.py", "tidy"): _SHOWS,
    ("kazma-core/kazma_core/provider_setup.py", "update"): _SHOWS,
    ("kazma-gateway/kazma_gateway/agent_handler/commands.py", "_model_menu"): _OTHER,
    # The menu's head line: the groups _model_menu built from offered()'s list.
    ("kazma-gateway/kazma_gateway/agent_handler/commands.py", "_model_menu_head"): _OTHER,
    ("kazma-gateway/kazma_gateway/agent_handler/commands.py", "_try_model_command"): _OTHER,
    ("kazma-gateway/kazma_gateway/agent_handler/commands.py", "resolve"): _OTHER,
    # A person's allowed models (S2-03), not a provider row's.
    ("kazma-ui/kazma_ui/people_api.py", "list_people"): _OTHER,
    ("kazma-ui/kazma_ui/providers.py", "list_providers"): _SHOWS,
    ("kazma-ui/kazma_ui/providers.py", "delete_provider_model"): _SHOWS,
    ("kazma-ui/kazma_ui/providers.py", "clear_discovered_provider_models"): _SHOWS,
    ("kazma-ui/kazma_ui/providers.py", "set_selected_models"): _SHOWS,
    ("kazma-ui/kazma_ui/routes_direct/system.py", "_debug_registry"): _SHOWS,
    ("kazma-ui/kazma_ui/setup_api.py", "setup_network_server"): _OTHER,
    ("kazma-ui/kazma_ui/swarm_panel/routes_general.py", "swarm_models"): _OTHER,
    ("kazma-ui/kazma_ui/x_reply_api.py", "x_reply_conversations"): _OTHER,
}

#: The readers that pick a model to call or offer: each asks ``row_serves``.
_PICKERS = {
    ("kazma-core/kazma_core/model_registry.py", "probe_model_for"),
    ("kazma-core/kazma_core/model_registry.py", "get_visible_models"),
    ("kazma-core/kazma_core/model_registry.py", "_first_ready_provider"),
    ("kazma-core/kazma_core/runtime/model_switch.py", "_first_model_for"),
    ("kazma-core/kazma_core/models/options.py", "_offered"),
    ("kazma-core/kazma_core/settings/model_registry.py", "get_models"),
}

_READ_BY_NAME = {"get_selected_models", "get_discovered_models", "_discovered_models"}


def _reads_models_key(node) -> bool:
    """``x.get("models", ...)`` or ``x["models"]`` read (not written)."""
    import ast

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        return bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == "models"
    return (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
            and isinstance(node.slice, ast.Constant) and node.slice.value == "models")


def _direct_readers(source: str) -> dict[str, bool]:
    """``{function: asks row_serves}`` for each function whose own body (not
    a nested one) reads a row's chosen, listed or discovered models."""
    import ast

    found: dict[str, bool] = {}

    def own(fn) -> tuple[set[str], bool]:
        names: set[str] = set()
        keyed = False
        stack = list(fn.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            keyed = keyed or _reads_models_key(node)
            stack.extend(ast.iter_child_nodes(node))
        return names, keyed

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name not in (
                "get_selected_models", "get_discovered_models"):
            names, keyed = own(node)
            if keyed or names & _READ_BY_NAME:
                found[node.name] = "row_serves" in names
    return found


def test_every_reader_of_a_rows_models_asks_row_serves() -> None:
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(
        ["git", "ls-files", "kazma-*/**/*.py", "scripts/*.py"], cwd=root,
        capture_output=True, text=True, check=True,
    ).stdout.split()
    readers: dict[tuple[str, str], bool] = {}
    for rel in listed:
        if "/tests/" in rel:
            continue
        source = (root / rel).read_text(encoding="utf-8")
        if "models" not in source:
            continue
        for name, asks in _direct_readers(source).items():
            readers[(rel, name)] = asks
    not_asking = sorted(k for k in _PICKERS if not readers.get(k))
    assert not not_asking, f"picks a model to call or offer without row_serves: {not_asking}"
    unasked = sorted(k for k, asks in readers.items() if not asks and k not in _DECLARED)
    assert not unasked, f"reads a row's models without row_serves, and is not declared: {unasked}"
    stale = sorted(set(_DECLARED) - set(readers))
    assert not stale, f"declared, no longer a reader: {stale}"
    assert not set(_DECLARED) & _PICKERS
    # Control: each way of reading is seen, and the same reader asking
    # row_serves passes.
    planted = (
        "def chosen(registry, name):\n"
        "    return registry.get_selected_models(name)[0]\n"
        "def listed(entry):\n"
        "    return list(entry.get('models') or [])[0]\n"
        "def indexed(row):\n"
        "    return row['models'][0]\n"
        "def found(registry, name):\n"
        "    return registry.get_discovered_models(name)[0]\n"
        "def held(self, name):\n"
        "    return self._discovered_models[name][0]\n"
        "def listed_served(entry):\n"
        "    return [m for m in entry.get('models') or [] if row_serves(entry, m)][0]\n"
        "def written(row, value):\n"
        "    row['models'] = value\n"
    )
    assert _direct_readers(planted) == {
        "chosen": False, "listed": False, "indexed": False, "found": False, "held": False,
        "listed_served": True,
    }
