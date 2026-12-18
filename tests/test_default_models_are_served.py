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
  maker shut down -- a chat model, or one that draws, speaks or transcribes
  (DALL-E 3 drew every paid image until 17 December 2026, seven months after
  OpenAI shut it down); the image, speech and transcription models Kazma
  sends are in the list and served;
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
    "kazma-core/kazma_core/models/modality.py": "which names speak or transcribe, old ones too",
    "kazma-core/kazma_core/council/prompts.py": "the names a seat's family is hidden by in the others' words, "
                                                "old ones too (o3): a model still writes them",
    "kazma-core/kazma_core/council/spend.py": "the thinking a retired reasoner billed outside its output limit: "
                                              "a seat still named so is held for it, so the cap holds",
}
#: A stopped model one file may still name, and why: it sends it only while
#: the model is served (the test of each says so).
USED_UNTIL_ITS_LAST_DAY = {
    ("kazma-core/kazma_core/voice/tts.py", "tts-1"): (
        "OpenAI's speech model: from its last day the OpenAI voice is not offered and a saved one is read by "
        "another provider (test_on_the_speech_models_last_day_kazma_neither_offers_nor_sends_it)"),
}
_PLACEHOLDER = re.compile(r"""(?:placeholder|value)=["']([^"']*)["']""")
#: A script's comments, and its quoted strings (Settings -> Voice listed
#: ``whisper-1`` in one until 17 December 2026; the gate read no script).
_JS_COMMENT = re.compile(r"/\*.*?\*/|(?<![:\\'\"])//[^\n]*", re.S)
_JS_STRING = re.compile(r"""'((?:\\.|[^'\\\n])*)'|"((?:\\.|[^"\\\n])*)"|`((?:\\.|[^`\\])*)`""")


def _stopped_names(day: str = "") -> set[str]:
    """The ids no provider in the list serves any more (on *day*, today by
    default)."""
    served = {row["model"].lower() for row in SHIPPED_PRICES if not has_stopped(row, day)}
    return {row["model"].lower() for row in SHIPPED_PRICES if has_stopped(row, day)} - served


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
    if path.endswith(".js"):
        for found in _JS_STRING.finditer(_JS_COMMENT.sub("", text)):
            value = next(g for g in found.groups() if g is not None)
            words += re.split(r"[\s,;()\"'`:/]+", value) if len(value) < 4000 else []
    for value in _PLACEHOLDER.findall(text):
        words += re.split(r"[\s,;]+", value)
    if path.endswith((".yaml", ".example", ".toml")):
        # Its values, not its comments.
        words += re.split(r"[\s=,\"']+", re.sub(r"(^|\s)#.*", r"\1", text, flags=re.M))
    return sorted({w for w in (w.strip(".").lower() for w in words) if w in stopped})


def _product_files() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "kazma-*/*.py", "kazma-*/*.html", "kazma-ui/kazma_ui/static/js/*.js",
         "kazma.yaml", ".env.example", "fly.toml"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [p for p in listed if "/tests/" not in p and "_tests/" not in p and not p.endswith(".min.js")]


def test_no_product_file_offers_a_model_its_maker_shut_down():
    stopped = _stopped_names()
    assert {"gpt-5-mini", "deepseek-chat", "claude-sonnet-4", "dall-e-3", "dall-e-2", "gpt-image-1"} <= stopped
    found = {p: names for p in _product_files() if p not in KNOWS_OLD_NAMES and (names := [
        n for n in _offers(p, (ROOT / p).read_text(encoding="utf-8"), stopped) if (p, n) not in USED_UNTIL_ITS_LAST_DAY])}
    assert found == {}, "name a model that is served (kazma_core.providers.default_model_for), or say why not"


def test_control_a_planted_offer_is_found():
    stopped = {"gpt-5-mini", "deepseek-chat"}
    assert _offers("a.py", 'def f():\n    return profile.get("model", "deepseek-chat")\n', stopped) == ["deepseek-chat"]
    assert _offers("a.py", 'x = "Add one (e.g. gpt-5-mini, or Gemini)."\n', stopped) == ["gpt-5-mini"]
    assert _offers("a.html", '<input placeholder="gpt-5-mini, gpt-5">', stopped) == ["gpt-5-mini"]
    assert _offers("kazma.yaml", "llm:\n  model: deepseek-chat\n", stopped) == ["deepseek-chat"]
    assert _offers("kazma.yaml", "# a stale gpt-5-mini entry\nllm:\n  model: x  # not deepseek-chat\n", stopped) == []
    assert _offers("a.py", '"""It was deepseek-chat."""\n# gpt-5-mini\nx = "gpt-5-mini-tts"\n', stopped) == []


def test_control_a_script_listing_a_stopped_model_is_found():
    """Settings -> Voice's list of OpenAI transcription models before
    17 December 2026, on the day ``whisper-1`` stops; a comment naming it is
    no offer."""
    old = ("        _sttFallbackModels(provider) {\n            var map = {\n"
           "                openai: [{ id: 'whisper-1', label: 'whisper-1' }],\n            };\n")
    stopped = _stopped_names("2027-02-26")
    assert _offers("kazma-ui/kazma_ui/static/js/settings_integrations.js", old, stopped) == ["whisper-1"]
    assert _offers("a.js", "// whisper-1 stopped\n/* tts-1 too */\nvar x = 'https://x/y';\n", stopped) == []
    assert _offers("a.html", '<option value="whisper-1">', stopped) == ["whisper-1"]


def test_control_the_paid_image_option_as_it_was_is_found():
    """The OpenAI image backend before 17 December 2026."""
    old = 'class DallEBackend:\n    def __init__(self, api_key=None, model: str = "dall-e-3") -> None:\n        pass\n'
    assert _offers("kazma-core/kazma_core/tools/image_backends/dall_e.py", old, _stopped_names()) == ["dall-e-3"]


# ── the models outside chat ─────────────────────────────────────────────


def _sent_outside_chat() -> dict[str, str]:
    """The model each OpenAI endpoint outside chat is sent, by what it does."""
    from kazma_core.tools.image_backends import dall_e
    from kazma_core.voice import stt, tts

    return {"draws": dall_e.MODEL, "transcribes": stt.OPENAI_STT_MODEL, "speaks": tts.OPENAI_TTS_MODEL}


def _sent_but_stopped() -> list[str]:
    """The models Kazma sends outside chat that their maker stopped, except
    one whose provider is no longer offered (OpenAI's voice from the last day
    of ``tts-1``: another provider reads)."""
    from kazma_core.voice.tts import list_tts_providers

    out = []
    for does, model in _sent_outside_chat().items():
        facts = model_details._catalog("openai", model)
        if not facts:
            out.append(f"{model} ({does}) is not in the price list")
        elif has_stopped(facts) and not (does == "speaks" and "openai" not in list_tts_providers()):
            out.append(f"{model} ({does}) is no longer served")
    return out


def test_the_image_speech_and_transcription_models_kazma_sends_are_served():
    assert _sent_but_stopped() == []


def test_on_the_speech_models_last_day_kazma_neither_offers_nor_sends_it(monkeypatch):
    """OpenAI stops ``tts-1`` on 2027-01-06 and names only a Realtime model
    after it: the OpenAI voice is no longer offered (its replies are read by
    another provider, ``tests/test_media_models.py``), and the gates pass."""
    from kazma_core import model_prices
    from kazma_core.voice.tts import list_tts_providers

    monkeypatch.setattr(model_prices, "_today", lambda: "2027-01-06")
    assert "openai" not in list_tts_providers() and _sent_but_stopped() == []
    text = (ROOT / "kazma-core/kazma_core/voice/tts.py").read_text(encoding="utf-8")
    assert [n for n in _offers("kazma-core/kazma_core/voice/tts.py", text, _stopped_names())
            if ("kazma-core/kazma_core/voice/tts.py", n) not in USED_UNTIL_ITS_LAST_DAY] == []


def test_control_a_stopped_model_still_offered_is_caught(monkeypatch):
    """The same day, with the OpenAI voice still offered: caught."""
    from kazma_core import model_prices
    from kazma_core.voice import tts

    monkeypatch.setattr(model_prices, "_today", lambda: "2027-01-06")
    monkeypatch.setattr(tts, "stopped_tts_providers", frozenset)
    assert _sent_but_stopped() == ["tts-1 (speaks) is no longer served"]


def test_control_the_gate_finds_the_speech_model_on_its_last_day():
    """``tts-1`` stops on 2027-01-06: the gate names it in tts.py from that
    day, and not the day before."""
    text = (ROOT / "kazma-core/kazma_core/voice/tts.py").read_text(encoding="utf-8")
    assert _offers("kazma-core/kazma_core/voice/tts.py", text, _stopped_names("2027-01-05")) == []
    assert "tts-1" in _offers("kazma-core/kazma_core/voice/tts.py", text, _stopped_names("2027-01-06"))
    assert has_stopped(model_details._catalog("openai", "whisper-1"), "2027-02-26")


#: The context window each Cloudflare default's model page gives (read
#: 2026-12-17): the list holds no context, and a model that cannot hold
#: Kazma's prompt with a chat's history answers nothing useful.
CLOUDFLARE_CONTEXT = {"@cf/meta/llama-3.3-70b-instruct-fp8-fast": 24_000, "@cf/google/gemma-4-26b-a4b-it": 256_000}


def test_cloudflares_default_holds_a_long_chat():
    assert CLOUDFLARE_CONTEXT[default_model_for("cloudflare")] >= 128_000
    # Control: the default before 17 December 2026.
    assert CLOUDFLARE_CONTEXT["@cf/meta/llama-3.3-70b-instruct-fp8-fast"] < 128_000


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
