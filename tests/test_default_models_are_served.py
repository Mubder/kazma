"""A new user's first model answers.

On 17 December 2026 the default model of ten provider presets was gone:
``gpt-5-mini`` had been shut down six days before, DeepSeek's
``deepseek-chat`` in July, Groq's ``llama-3.3-70b-versatile`` in August. A
user who added a key started with a model nobody answers. Kazma's price list
(``model_prices.json``) says what each provider serves and when it stops, so:

* every preset's default model is in the list under that preset, is served,
  has no last day already passed, and can call tools -- or is declared here
  with the reason; ``scripts/model_prices.py check`` lists the ones that stop
  within 90 days;
* no product file offers, as a fallback or an example to copy, a model its
  maker shut down;
* the rules that read a model's name know today's names: a model that sees
  images is never called blind.

A model an install already uses is its owner's: it is said to have stopped
(Model details, the provider's page) and never changed.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from kazma_core import model_details
from kazma_core.model_prices import SHIPPED_PRICES, has_stopped
from kazma_core.providers import PROVIDER_PRESETS, default_model_for, default_model_for_row

ROOT = Path(__file__).resolve().parents[1]

#: Presets whose default the price list does not hold, and why.
NOT_IN_THE_LIST = {
    "openrouter": "its own model list states its prices; scripts/model_prices.py check asks that list for the default",
    "nvidia": "build.nvidia.com gives no price per token for its endpoints",
    "perplexity": "Perplexity ended support for Sonar's own API on 2026-09-27 and still answers it, at a price "
                  "no page gives for that name; it calls no tools",
}
#: Presets with no default: the user types or picks a model of their own.
NO_DEFAULT = {
    "azure": "a deployment has the name its owner gave it",
    "bedrock": "the models an AWS account may call are its own",
    "custom": "any address",
    "fireworks": "picked from the provider's list",
    "huggingface": "picked from the provider's list",
    "siliconflow": "picked from the provider's list",
    "novita": "picked from the provider's list",
    "hyperbolic": "picked from the provider's list",
}


def _default_problems(presets: dict[str, dict[str, Any]], catalog: dict[str, dict[str, Any]]) -> list[str]:
    out = []
    for preset, declared in presets.items():
        model = declared["default_model"]
        if declared["local"]:
            if model:
                out.append(f"{preset}: a server on this computer has the models its owner put there")
            continue
        if not model:
            if preset not in NO_DEFAULT:
                out.append(f"{preset}: no default model, and no reason given")
            continue
        facts = model_details._catalog(preset, model) if catalog is model_details.CATALOG else catalog.get(preset, {}).get(model, {})
        if not facts:
            if preset not in NOT_IN_THE_LIST:
                out.append(f"{preset}: {model} is not in the price list")
            continue
        if preset in NOT_IN_THE_LIST:
            out.append(f"{preset}: {model} is in the list, so its reason here is stale")
        if has_stopped(facts):
            out.append(f"{preset}: {model} is no longer served")
        if facts.get("tools") is not True:
            out.append(f"{preset}: nothing says {model} can call tools")
    return out


def test_every_presets_default_is_served_and_calls_tools():
    assert _default_problems(PROVIDER_PRESETS, model_details.CATALOG) == []
    assert not {*NOT_IN_THE_LIST, *NO_DEFAULT} - set(PROVIDER_PRESETS)


def test_control_each_way_a_default_goes_wrong_is_caught():
    def preset(model: str, local: bool = False) -> dict[str, Any]:
        return {"default_model": model, "local": local}

    said = _default_problems(
        {"openai": preset("gpt-5-mini"), "xai": preset("grok-9"), "groq": preset("soon"), "zai": preset("mute"),
         "deepseek": preset("fine"), "mistral": preset(""), "ollama": preset("llama3", local=True)},
        {"openai": {"gpt-5-mini": {"tools": True, "retired": True}},
         "groq": {"soon": {"tools": True, "deprecated_on": "2026-08-16"}},
         "zai": {"mute": {"tools": None}}, "deepseek": {"fine": {"tools": True, "deprecated_on": "2999-01-01"}}})
    assert [line.split(":")[0] for line in said] == ["openai", "xai", "groq", "zai", "mistral", "ollama"], said


def test_the_shutdowns_that_broke_the_old_defaults_are_known():
    """The old defaults themselves, read from the list."""
    for preset, model in (("openai", "gpt-5-mini"), ("deepseek", "deepseek-chat"), ("groq", "llama-3.3-70b-versatile")):
        assert has_stopped(model_details._catalog(preset, model)), model
        assert not has_stopped(model_details._catalog(preset, default_model_for(preset)))


def test_a_last_day_is_the_first_day_without_the_model():
    facts = {"deprecated_on": "2027-01-14"}
    assert [has_stopped(facts, day) for day in ("2027-01-13", "2027-01-14", "2027-01-15")] == [False, True, True]
    assert has_stopped({"retired": True}) and not has_stopped({}) and not has_stopped({"read_on": "2020-01-01"})


def test_a_google_row_gets_a_model_its_api_serves():
    """Both Google presets' default answers at ``global`` alone; a row in one
    region, with a key or with Application Default Credentials, gets another."""
    from kazma_core.providers import GEMINI_MODELS, vertex_key_models

    assert default_model_for("google") == "gemini-3.8-flash"
    assert default_model_for_row({"name": "google", "google_mode": "ai_studio"}, "google") == "gemini-3.8-flash"
    adc = default_model_for_row({"name": "google", "google_mode": "vertex_ai", "location": "us-central1"}, "google")
    assert adc in GEMINI_MODELS and f"google/{adc}" in vertex_key_models("us-central1")
    assert default_model_for_row({"preset": "vertex_key", "location": "global"}) == "google/gemini-3.8-flash"
    assert default_model_for_row({"preset": "vertex_key", "location": "us-central1"}) in vertex_key_models("us-central1")


@pytest.mark.parametrize(("project", "models"), [("", "AI_STUDIO_MODELS"), ("my-project", "GEMINI_MODELS")])
def test_a_new_install_lists_the_gemini_models_its_sign_in_reaches(monkeypatch, project, models):
    from kazma_core import model_registry_store, providers

    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(model_registry_store, "detect_gcp_project_id", lambda: project)
    first = next(r for r in model_registry_store.default_provider_entries() if r["name"] == "google")
    seeded = next(r for r in model_registry_store.seed_missing_presets([])[0] if r["name"] == "google")
    assert first["models"] == seeded["models"] == getattr(providers, models)
    assert default_model_for_row(first, "google") == first["models"][0]


# ── nothing offers a model its maker shut down ──────────────────────────

#: Files that must know old names, and why.
KNOWS_OLD_NAMES = {
    "kazma-core/kazma_core/config_defaults.py": "values kazma.yaml shipped before",
    "kazma-core/kazma_core/anthropic_llm.py": "the output limits of old Claude models",
    "kazma-core/kazma_core/vision_capability.py": "which names see images, old ones too",
}
_PLACEHOLDER = re.compile(r"""placeholder=["']([^"']*)["']""")


def _stopped_names() -> set[str]:
    """The ids no provider in the list serves any more."""
    served = {row["model"].lower() for row in SHIPPED_PRICES if not has_stopped(row)}
    return {row["model"].lower() for row in SHIPPED_PRICES if has_stopped(row)} - served


def _offers(path: str, text: str, stopped: set[str]) -> list[str]:
    """The stopped models a product file holds as a value (never a comment or
    a docstring) or shows as an example to copy."""
    words: list[str] = []
    if path.endswith(".py"):
        tree = ast.parse(text)
        docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                words += re.split(r"[\s,;()\"'`:/]+", node.value) if len(node.value) < 4000 else []
    for value in _PLACEHOLDER.findall(text):
        words += re.split(r"[\s,;]+", value)
    if path.endswith((".yaml", ".example", ".toml")):
        words += re.split(r"[\s=,\"']+", text)
    return sorted({w for w in (w.strip(".").lower() for w in words) if w in stopped})


def _product_files() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "kazma-*/*.py", "kazma-*/*.html", "kazma-ui/kazma_ui/static/js/*.js",
         "kazma.yaml", ".env.example", "fly.toml"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [p for p in listed if "/tests/" not in p and "_tests/" not in p and not p.endswith(".min.js")]


def test_no_product_file_offers_a_model_its_maker_shut_down():
    stopped = _stopped_names()
    assert {"gpt-5-mini", "deepseek-chat", "claude-sonnet-4"} <= stopped
    found = {p: names for p in _product_files()
             if p not in KNOWS_OLD_NAMES and (names := _offers(p, (ROOT / p).read_text(encoding="utf-8"), stopped))}
    assert found == {}, "name a model that is served (kazma_core.providers.default_model_for), or say why not"


def test_control_a_planted_offer_is_found():
    stopped = {"gpt-5-mini", "deepseek-chat"}
    assert _offers("a.py", 'def f():\n    return profile.get("model", "deepseek-chat")\n', stopped) == ["deepseek-chat"]
    assert _offers("a.py", 'x = "Add one (e.g. gpt-5-mini, or Gemini)."\n', stopped) == ["gpt-5-mini"]
    assert _offers("a.html", '<input placeholder="gpt-5-mini, gpt-5">', stopped) == ["gpt-5-mini"]
    assert _offers("kazma.yaml", "llm:\n  model: deepseek-chat\n", stopped) == ["deepseek-chat"]
    assert _offers("a.py", '"""It was deepseek-chat."""\n# gpt-5-mini\nx = "gpt-5-mini-tts"\n', stopped) == []


# ── the rules that read names ───────────────────────────────────────────


def test_a_model_that_sees_images_is_never_called_blind_by_its_name(monkeypatch):
    """The name decides for a provider the list does not cover: "deepseek*"
    was blind, and DeepSeek's V4.1 Flash is not."""
    from kazma_core import vision_capability

    monkeypatch.setattr(vision_capability, "_known_vision", lambda _model: None)
    plain = {row["model"].lower().rsplit("/", 1)[-1]: set() for row in SHIPPED_PRICES}
    for row in SHIPPED_PRICES:
        plain[row["model"].lower().rsplit("/", 1)[-1]].add(row["vision"])
    blind = [name for name, sees in plain.items()
             if True in sees and False not in sees and vision_capability.classify(name) == "text"]
    # DeepSeek answers this old name with V4.1 Flash; every other host serves the old, blind model.
    assert [n for n in blind if n != "deepseek-v4-flash"] == []
    for name in ("gpt-6.1-terra", "gpt-6.2-sol", "gemini-3.8-flash", "claude-sonnet-5-5", "grok-4.7", "deepseek-flash",
                 "kimi-k3.1-pro", "MiniMax-M3.1-Flash", "glm-5.3-flash", "gemma-4-31B-it", "mistral-large-4-0"):
        assert vision_capability.classify(name) == "vision", name
    for name in ("deepseek-v4-pro", "deepseek-r1", "gpt-oss-120b", "glm-5.3", "glm-4.6"):
        assert vision_capability.classify(name) != "vision", name


def test_the_examples_for_someone_with_no_vision_model_all_see_images():
    from kazma_core.tools.vision_analyze import _vision_examples

    for provider in ("openai", "google", "anthropic"):
        assert default_model_for(provider) in _vision_examples()
        assert model_details._catalog(provider, default_model_for(provider))["vision"] is True


def test_a_worker_with_no_model_is_not_handed_the_dearest_one():
    """The swarm's pick by name knows today's everyday models, and leaves a
    flagship to the owner's choice."""
    from kazma_core.models.selection import _PREFERENCE_PATTERNS, _matches

    for kind, patterns in _PREFERENCE_PATTERNS.items():
        assert not _matches("gpt-6.3-astra", patterns) and not _matches("gpt-6.2-sol", patterns), kind
    names = {kind.name: patterns for kind, patterns in _PREFERENCE_PATTERNS.items()}
    assert _matches("gpt-6.1-terra", names["GENERAL"]) and _matches("gpt-6-luna", names["FAST"])


# ── a saved choice is the owner's ───────────────────────────────────────


def test_a_saved_model_that_stopped_is_said_and_kept(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_core.config_store import ConfigStore
    from kazma_core.model_registry import ModelRegistry
    from kazma_ui.providers import create_providers_router
    from kazma_ui.settings import create_settings_router

    monkeypatch.setattr("kazma_core.model_registry_store.detect_gcp_project_id", lambda: "")
    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    try:
        store.set("providers.list", [
            {"name": "openai", "preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": "sk-demo-openai-key",
             "models": ["gpt-5-mini", "gpt-6.1-terra"], "enabled": True},
            {"name": "groq", "preset": "groq", "base_url": "https://api.groq.com/openai/v1", "api_key": "demo-groq-key",
             "models": ["openai/gpt-oss-120b"], "enabled": True}], category="providers")
        store.batch_set([("registry.active_provider", "openai", "registry"),
                         ("registry.active_model", "gpt-5-mini", "registry")])
        registry = ModelRegistry(store)
        registry._deserialize()  # what get_model_registry does
        for module in ("kazma_core.model_registry", "kazma_ui.providers"):
            monkeypatch.setattr(f"{module}.get_model_registry", lambda: registry)
        (tmp_path / "t").mkdir()
        app = FastAPI()
        app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "t"))))
        app.include_router(create_providers_router(store))
        client = TestClient(app)
        rows = {r["ref"]: r for r in client.get("/api/settings/model-details").json()["models"]}
        assert (rows["openai:gpt-5-mini"]["stopped"], rows["openai:gpt-5-mini"]["stops_on"]) == (True, "2026-12-11")
        assert (rows["openai:gpt-6.1-terra"]["stopped"], rows["openai:gpt-6.1-terra"]["stops_on"]) == (False, "")
        listed = {p["name"]: p for p in client.get("/api/providers").json()}
        assert listed["openai"]["stopped_models"] == ["gpt-5-mini"] and listed["groq"]["stopped_models"] == []
        # Said, and nothing was changed: not the default, not the list.
        assert store.get("registry.active_model") == "gpt-5-mini"
        assert registry.get_active_profile()["model"] == "gpt-5-mini"
    finally:
        store.close()
