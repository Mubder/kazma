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
        vertex_key_needs_global,
        vertex_key_starter_models,
    )

    at_global = vertex_key_models("global")
    in_region = vertex_key_models("us-central1")
    assert "google/gemini-2.0-flash" not in at_global + in_region
    assert at_global[:3] == ["google/gemini-3.1-flash-lite", "google/gemini-3.8-flash",
                             "google/gemini-2.5-flash-lite"]
    assert vertex_key_models("") == at_global
    assert "google/gemini-3.1-flash-lite" not in in_region
    assert "google/gemini-3.8-flash" not in in_region
    assert in_region[0] == "google/gemini-2.5-flash-lite"
    assert vertex_key_starter_models("global") == at_global[:3]
    assert vertex_key_starter_models("europe-west4") == ["google/gemini-2.5-flash-lite"]
    assert vertex_key_default_model("global") == "google/gemini-3.1-flash-lite"
    assert vertex_key_default_model("us-central1") == "google/gemini-2.5-flash-lite"
    assert vertex_key_needs_global("gemini-3.8-flash") and not vertex_key_needs_global("gemini-2.5-pro")
    # Control: the Google Gemini preset's own list is not this one.
    assert "gemini-2.0-flash" in GEMINI_MODELS


def test_the_preset_starts_with_the_cheap_good_models() -> None:
    from kazma_core.providers import catalog, default_model_for

    entry = next(p for p in catalog() if p["id"] == "vertex_key")
    assert entry["starter_models"] == ["google/gemini-3.1-flash-lite", "google/gemini-3.8-flash",
                                       "google/gemini-2.5-flash-lite"]
    assert default_model_for("vertex_key") == "google/gemini-3.1-flash-lite"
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
    assert registry.probe_model_for("vertex_key") == "google/gemini-3.1-flash-lite"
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


#: The functions that read a row's chosen models directly and are not asked
#: for a model to call: they keep, rewrite or show the selection. Every other
#: reader asks ``row_serves`` (or reads ``get_visible_models``, which does).
_KEEPS_OR_SHOWS_THE_SELECTION = {
    ("kazma-core/kazma_core/model_registry.py", "_prune_stale_selected_models"),
    ("kazma-core/kazma_core/model_registry.py", "remove_provider_model"),
    ("kazma-core/kazma_core/provider_setup.py", "tidy"),
    ("kazma-ui/kazma_ui/providers.py", "list_providers"),
    ("kazma-ui/kazma_ui/providers.py", "delete_provider_model"),
    ("kazma-ui/kazma_ui/providers.py", "clear_discovered_provider_models"),
    ("kazma-ui/kazma_ui/providers.py", "set_selected_models"),
}


def _direct_readers(source: str) -> dict[str, bool]:
    """``{function: asks row_serves}`` for each function whose own body (not
    a nested one) reads ``get_selected_models``."""
    import ast

    found: dict[str, bool] = {}

    def own_names(fn) -> set[str]:
        names: set[str] = set()
        stack = list(fn.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            stack.extend(ast.iter_child_nodes(node))
        return names

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != "get_selected_models":
            names = own_names(node)
            if "get_selected_models" in names:
                found[node.name] = "row_serves" in names
    return found


def test_every_direct_reader_of_chosen_models_asks_row_serves() -> None:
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
        if "get_selected_models" not in source:
            continue
        for name, asks in _direct_readers(source).items():
            readers[(rel, name)] = asks
    assert ("kazma-core/kazma_core/model_registry.py", "probe_model_for") in readers
    unasked = sorted(k for k, asks in readers.items() if not asks and k not in _KEEPS_OR_SHOWS_THE_SELECTION)
    assert not unasked, f"reads a row's chosen models to call one, without row_serves: {unasked}"
    stale = sorted(_KEEPS_OR_SHOWS_THE_SELECTION - set(readers))
    assert not stale, f"listed as keeping the selection, no longer a reader: {stale}"
    # Control: a planted reader that takes the first chosen model is seen,
    # and the same reader asking row_serves passes.
    planted = (
        "def pick(registry, name):\n"
        "    return registry.get_selected_models(name)[0]\n"
        "def pick_served(registry, entry, name):\n"
        "    return [m for m in registry.get_selected_models(name) if row_serves(entry, m)][0]\n"
    )
    assert _direct_readers(planted) == {"pick": False, "pick_served": True}
