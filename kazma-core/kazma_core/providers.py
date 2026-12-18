"""The provider catalog: every provider Kazma knows, as data (providers stage 2).

One list, read by every screen and every code path: the server's presets,
the Settings dialog (``GET /api/providers/catalog``), the setup guide, the
client builder and model discovery. Until 2026-11-08 the Settings page kept
its own ten presets, already different from these twenty, and a provider's
wire format, sign-in and default model lived in three other tables.

Each entry says:

* ``name`` -- what the pages show; ``docs`` -- where the provider hands out
  keys (or its documentation);
* ``base_url`` -- its address (empty when the client computes it: Azure,
  Bedrock, Vertex); ``models_endpoint`` -- where its model list is;
* ``api_style`` -- the wire format the client speaks (``openai``,
  ``anthropic``, ``azure``, ``bedrock``, ``google``);
* ``auth`` -- how it signs in: ``bearer``, ``x-api-key``, ``api-key``,
  ``aws`` (SigV4), ``google`` (an AI Studio key or Vertex credentials),
  ``x-goog-api-key`` (a Google Agent Platform key, that header only) or
  ``none``; ``auth_header`` is the older spelling, kept for readers of it;
* ``form`` -- which fields the Settings dialog asks for: ``key`` (an address
  and a key), ``azure`` (endpoint, key, API version, deployment),
  ``bedrock`` (region and AWS keys), ``google`` (AI Studio key, or Vertex
  project and region), ``vertex_key`` (an Agent Platform key, a project and
  a location), ``local`` (an address, no key);
* ``kind`` -- ``chat``, or ``speech`` for a speech-to-text service (kept out
  of every chat model list);
* ``local`` -- a server on this computer or network (no key, no cost);
* ``default_model`` -- the model to try when nothing else names one;
* ``url_hint`` -- what to change in the address, when it has a placeholder.

Where a provider has several addresses, what its keys look like and where a
key is made are :mod:`kazma_core.provider_endpoints`; :func:`catalog` serves
both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "AGENT_PLATFORM_MODELS",
    "AGENT_PLATFORM_RETIRED",
    "AGENT_PLATFORM_STARTER_MODELS",
    "AI_STUDIO_MODELS",
    "GEMINI_MODELS",
    "GOOGLE_API_KEY_HEADER",
    "PROVIDER_PRESETS",
    "RETIRED_PRESET_URLS",
    "VertexKeyCall",
    "add_row_headers",
    "apply_auth_headers",
    "catalog",
    "default_location",
    "calls_vertex_with_adc",
    "default_model_for",
    "default_model_for_row",
    "env_key_for",
    "get_base_url",
    "get_preset",
    "google_model_id",
    "is_local_preset",
    "is_speech_provider",
    "is_vertex_key",
    "list_providers",
    "prepare_vertex_key_entry",
    "row_serves",
    "vertex_key_base_url",
    "vertex_key_call",
    "vertex_key_default_model",
    "vertex_key_from_environment",
    "vertex_key_location_ok",
    "vertex_key_models",
]

# The Gemini models Vertex AI serves in one region, for a Google row signed
# in with Application Default Credentials (``us-central1`` by default). They
# are hardcoded because Vertex AI does not expose a static /models REST
# endpoint -- the base URL is computed dynamically per project/location.
# No region serves a 3.x model (Google's locations page, 2026-12-17, and a
# 404 measured at us-central1 on 2026-12-01).
GEMINI_MODELS: list[str] = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.5-flash-lite",
]

#: Google AI Studio's models until a key has asked for its own list, the
#: preset's default first. Since 2026-12-01 AI Studio answers
#: ``gemini-2.5-flash`` and ``gemini-2.5-pro`` with newer models.
AI_STUDIO_MODELS: list[str] = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

#: The ``vertex_key`` preset's own list, the default first:
#: ``(model, served in one region too)``. Measured with an API key on the
#: OpenAI-compatible address on 2026-12-01: the 3.x models answered at
#: ``global`` and were 404 at ``us-central1``; ``gemini-2.5-flash-lite``
#: answered at both; ``gemini-2.0-flash`` was 404 at both (retired), so it
#: is not listed. The Application Default Credentials list is
#: :data:`GEMINI_MODELS`.
AGENT_PLATFORM_MODELS: tuple[tuple[str, bool], ...] = (
    ("gemini-3.8-flash", False),
    ("gemini-3.1-flash-lite", False),
    ("gemini-2.5-flash-lite", True),
    ("gemini-2.5-flash", True),
    ("gemini-2.5-pro", True),
)

#: Answered 404 by Agent Platform at ``global`` and in a region (2026-12-01):
#: never the model a row is checked or called with while another is chosen.
AGENT_PLATFORM_RETIRED: tuple[str, ...] = ("gemini-2.0-flash",)

#: Chosen for a new Agent Platform row, the default first. A row in one region
#: gets the ones that region serves.
AGENT_PLATFORM_STARTER_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite",
)

#: Google's Agent Platform key travels in this header and in no other.
#: ``Authorization: Bearer`` is refused (401, expected an OAuth token).
GOOGLE_API_KEY_HEADER = "x-goog-api-key"


#: A preset's earlier address, by preset: a stored row still on it is moved
#: to the preset's address at boot (``seed_missing_presets``). An address the
#: owner typed is never touched -- only one the preset itself once gave.
RETIRED_PRESET_URLS: dict[str, tuple[str, ...]] = {
    "cohere": ("https://api.cohere.ai/v1",),
}


def _p(name: str, base_url: str, docs: str = "", *, api_style: str = "openai", auth: str = "bearer",
       form: str = "key", kind: str = "chat", local: bool = False, default_model: str = "",
       models_endpoint: str = "/models", url_hint: str = "") -> dict[str, Any]:
    header = {"bearer": "Bearer", "x-api-key": "x-api-key", "api-key": "api-key", "aws": "Bearer",
              "google": "Bearer", "x-goog-api-key": GOOGLE_API_KEY_HEADER, "none": ""}[auth]
    return {
        "name": name, "base_url": base_url, "docs": docs, "api_style": api_style, "auth": auth,
        "auth_header": header, "form": form, "kind": kind, "local": local,
        "default_model": default_model, "models_endpoint": models_endpoint, "url_hint": url_hint,
    }


#: A preset's ``default_model`` is what a new user who adds a key starts with:
#: served today, able to call tools, and priced in Kazma's list, or declared
#: with the reason (tests/test_default_models_are_served.py). It is read again
#: with the prices each month (docs/docs/ops/model-prices.md): when a maker
#: shuts one down, its next general model at a like price takes its place. A
#: model an install already uses is its owner's and never changes here.
PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    # ── Model makers ────────────────────────────────────────────────────
    "openai": _p("OpenAI", "https://api.openai.com/v1", "https://platform.openai.com/api-keys",
                 default_model="gpt-6.1-terra"),
    "anthropic": _p("Anthropic", "https://api.anthropic.com/v1", "https://console.anthropic.com/keys",
                    api_style="anthropic", auth="x-api-key", default_model="claude-sonnet-5-5"),
    "google": _p("Google Gemini", "", "https://aistudio.google.com/apikey", api_style="google",
                 auth="google", form="google", default_model="gemini-3.8-flash", models_endpoint=""),
    # Measured 2026-12-01: an AQ. key is accepted on this OpenAI-compatible
    # address only in x-goog-api-key. Bearer is 401. The same key on AI Studio
    # is 402 (no prepaid balance) — this preset never calls that host. Its
    # default model is the first of AGENT_PLATFORM_STARTER_MODELS, at its
    # default location (global); a row in one region gets
    # vertex_key_default_model(location) instead.
    "vertex_key": {**_p("Google Agent Platform (API key)", "",
                        "https://console.cloud.google.com/apis/credentials",
                        auth="x-goog-api-key", form="vertex_key",
                        default_model="google/gemini-3.8-flash", models_endpoint=""),
                   # What the setup guide ticks for a new row at global.
                   "starter_models": ["google/" + m for m in AGENT_PLATFORM_STARTER_MODELS]},
    "deepseek": _p("DeepSeek", "https://api.deepseek.com/v1", "https://platform.deepseek.com/api_keys",
                   default_model="deepseek-flash"),
    "xai": _p("xAI / Grok", "https://api.x.ai/v1", "https://console.x.ai", default_model="grok-4.7"),
    "mistral": _p("Mistral AI", "https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys",
                  default_model="mistral-large-latest"),
    "cohere": _p("Cohere", "https://api.cohere.ai/compatibility/v1", "https://dashboard.cohere.com/api-keys",
                 default_model="command-a-03-2025"),
    # Z.AI serves its OpenAI-compatible API at /v4, not /v1: declared here so
    # nothing appends a version to it -- the mistake that made every GLM call
    # 404 while the Settings page reported the provider healthy.
    "zai": _p("Z.AI (GLM)", "https://api.z.ai/api/paas/v4", "https://z.ai/manage-apikey/apikey-list",
              default_model="glm-4.6"),
    "moonshot": _p("Moonshot AI (Kimi)", "https://api.moonshot.ai/v1", "https://platform.moonshot.ai/console/api-keys",
                   default_model="kimi-k3.1-pro"),
    "minimax": _p("MiniMax", "https://api.minimax.io/v1", "https://www.minimax.io/platform/user-center/basic-information/interface-key",
                  default_model="MiniMax-M3.1-Flash"),
    "dashscope": _p("Qwen (Alibaba Cloud Model Studio)", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                    "https://modelstudio.console.alibabacloud.com/?tab=playground#/api-key",
                    default_model="qwen3.7-plus"),
    "perplexity": _p("Perplexity", "https://api.perplexity.ai", "https://www.perplexity.ai/settings/api",
                     default_model="sonar"),
    "ai21": _p("AI21 Labs", "https://api.ai21.com/studio/v1", "https://studio.ai21.com/account/api-key",
               default_model="jamba-large"),
    # ── Model hosts and routers ────────────────────────────────────────
    "openrouter": _p("OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/keys",
                     default_model="openai/gpt-6.1-terra"),
    "groq": _p("Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys",
               default_model="openai/gpt-oss-120b"),
    "cerebras": _p("Cerebras", "https://api.cerebras.ai/v1", "https://cloud.cerebras.ai/platform",
                   default_model="gpt-oss-120b"),
    "together": _p("Together AI", "https://api.together.xyz/v1", "https://api.together.ai/settings/api-keys",
                   default_model="deepseek-ai/DeepSeek-V4.1-Flash"),
    "fireworks": _p("Fireworks AI", "https://api.fireworks.ai/inference/v1", "https://fireworks.ai/account/api-keys"),
    "deepinfra": _p("DeepInfra", "https://api.deepinfra.com/v1/openai", "https://deepinfra.com/dash/api_keys",
                    default_model="meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    "huggingface": _p("Hugging Face Inference Providers", "https://router.huggingface.co/v1",
                      "https://huggingface.co/settings/tokens"),
    "nvidia": _p("NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "https://build.nvidia.com",
                 default_model="nvidia/nemotron-3-ultra-550b-a55b"),
    "sambanova": _p("SambaNova Cloud", "https://api.sambanova.ai/v1", "https://cloud.sambanova.ai/apis",
                    default_model="MiniMax-M3.1-Flash"),
    "siliconflow": _p("SiliconFlow", "https://api.siliconflow.com/v1", "https://cloud.siliconflow.com/account/ak"),
    "novita": _p("Novita AI", "https://api.novita.ai/openai/v1", "https://novita.ai/settings/key-management"),
    "hyperbolic": _p("Hyperbolic", "https://api.hyperbolic.xyz/v1", "https://app.hyperbolic.xyz/settings"),
    "cloudflare": _p("Cloudflare Workers AI", "https://api.cloudflare.com/client/v4/accounts/ACCOUNT_ID/ai/v1",
                     "https://dash.cloudflare.com/profile/api-tokens",
                     # Calls tools, sees images, 256,000 tokens of context (its
                     # model page, 2026-12-17); Llama 3.3 70B held 24,000, too
                     # few for Kazma's prompt with a chat's history.
                     default_model="@cf/google/gemma-4-26b-a4b-it",
                     url_hint="Replace ACCOUNT_ID with your Cloudflare account id."),
    # ── Cloud platforms with their own sign-in ────────────────────────
    "azure": _p("Azure OpenAI", "", "https://learn.microsoft.com/azure/ai-services/openai",
                api_style="azure", auth="api-key", form="azure", models_endpoint=""),
    "bedrock": _p("AWS Bedrock", "", "https://console.aws.amazon.com/bedrock",
                  api_style="bedrock", auth="aws", form="bedrock", models_endpoint=""),
    # ── On this computer or network ───────────────────────────────────
    "ollama": _p("Ollama (Local)", "http://127.0.0.1:11434/v1", "https://ollama.com/download",
                 auth="none", form="local", local=True),
    "lm-studio": _p("LM Studio (Local)", "http://localhost:1234/v1", "https://lmstudio.ai",
                    auth="none", form="local", local=True),
    "vllm": _p("vLLM", "http://localhost:8000/v1", "https://docs.vllm.ai", auth="none", form="local", local=True),
    "llamacpp": _p("llama.cpp server", "http://localhost:8080/v1", "https://github.com/ggml-org/llama.cpp",
                   auth="none", form="local", local=True),
    "localai": _p("LocalAI", "http://localhost:8080/v1", "https://localai.io", auth="none", form="local", local=True),
    "jan": _p("Jan", "http://localhost:1337/v1", "https://jan.ai", auth="none", form="local", local=True),
    # ── Your own ──────────────────────────────────────────────────────
    "custom": _p("Custom Endpoint", "", ""),
}


def catalog() -> list[dict[str, Any]]:
    """Every preset as the pages read it (``GET /api/providers/catalog``):
    ``custom`` last, as the dialog's "any other" choice."""
    from kazma_core.provider_endpoints import setup_data

    order = [pid for pid in PROVIDER_PRESETS if pid != "custom"] + ["custom"]
    return [{"id": pid, **PROVIDER_PRESETS[pid], **setup_data(pid, PROVIDER_PRESETS[pid])} for pid in order]


def is_local_preset(provider: str) -> bool:
    """True for a preset that runs on this computer or network."""
    return bool((PROVIDER_PRESETS.get((provider or "").strip().lower()) or {}).get("local"))


def is_speech_provider(entry: Any) -> bool:
    """True for a provider row (or preset id) that serves speech, not chat.

    A row is speech by its address, its ``kind`` or its models
    (``models.modality.row_is_speech``)."""
    if isinstance(entry, str):
        return str((PROVIDER_PRESETS.get(entry.strip().lower()) or {}).get("kind") or "chat") == "speech"
    if isinstance(entry, dict):
        from kazma_core.models.modality import row_is_speech

        return row_is_speech(entry)
    return False


def env_key_for(provider: str) -> str:
    """The environment variable Kazma reads a key from. ``Z.AI`` -> ``Z_AI_API_KEY``.

    Every non-alphanumeric character becomes ``_``. Replacing only hyphens left
    the dot in place and produced ``Z.AI_API_KEY`` -- a name no shell can
    export -- so the environment fallback was silently unreachable for any
    provider whose name is not plain alphanumerics. The live-probe script had
    already hit this and fixed it locally; the runtime that actually resolves
    keys for chat and for the Test button kept the broken spelling.

    One definition, so a provider that can be configured by env can be
    configured by env everywhere.
    """
    import re

    return f"{re.sub(r'[^A-Z0-9]', '_', provider.upper())}_API_KEY"


def get_preset(provider: str) -> dict[str, str] | None:
    """Get the preset dict for a provider key, or None if unknown."""
    return PROVIDER_PRESETS.get(provider)


def list_providers() -> list[dict[str, str]]:
    """Return all known providers as a list of {key, name, base_url}."""
    return [
        {"key": key, "name": val["name"], "base_url": val["base_url"]}
        for key, val in PROVIDER_PRESETS.items()
    ]


def get_base_url(provider: str) -> str:
    """Get the default base URL for a provider, or empty string."""
    preset = PROVIDER_PRESETS.get(provider)
    return preset["base_url"] if preset else ""


def _drop_header(headers: dict[str, str], name: str) -> None:
    """Remove *name* from *headers* in every case spelling: two spellings of
    one header are two headers on the wire."""
    for held in [n for n in headers if str(n).lower() == name.lower()]:
        del headers[held]


def apply_auth_headers(headers: dict[str, str], auth_header: str, api_key: str) -> dict[str, str]:
    """Put *api_key* on *headers* the way *auth_header* declares. One copy.

    Bearer (and an empty scheme) is ``Authorization``. Any other scheme is
    that header's name. ``x-api-key`` also sets ``anthropic-version`` when
    the caller has not. The header set here replaces one of the same name
    in any case spelling already in *headers*. ``x-goog-api-key`` removes
    ``Authorization`` in any spelling: Google refuses that header.
    A chat client then adds the row's own headers with
    :func:`add_row_headers`.
    """
    scheme = str(auth_header or "Bearer")
    key = str(api_key or "")
    if scheme in ("", "Bearer"):
        if key:
            _drop_header(headers, "Authorization")
            headers["Authorization"] = f"Bearer {key}"
        return headers
    if key:
        _drop_header(headers, scheme)
        headers[scheme] = key
    if scheme == "x-api-key" and not any(str(n).lower() == "anthropic-version" for n in headers):
        headers["anthropic-version"] = "2023-06-01"
    if scheme == GOOGLE_API_KEY_HEADER:
        _drop_header(headers, "Authorization")
    return headers


def add_row_headers(headers: dict[str, str], row_headers: Mapping[str, str] | None,
                    auth_header: str) -> dict[str, str]:
    """Add a provider row's own headers to *headers*, after the key is on them.

    The row's header wins over one of the same name in any case spelling
    (providers stage 2: a gateway signs in with its own ``Authorization``).
    One exception: with Google's API-key header, ``Authorization`` is never
    sent, whoever put it there (Google refuses that header).
    """
    for name, value in (row_headers or {}).items():
        _drop_header(headers, str(name))
        headers[str(name)] = str(value)
    if str(auth_header or "") == GOOGLE_API_KEY_HEADER:
        _drop_header(headers, "Authorization")
    return headers


def google_model_id(model: str) -> str:
    """``google/<model>``, once. An id that already has the prefix stays."""
    text = str(model or "").strip()
    if not text or text.startswith("google/"):
        return text
    return "google/" + text


def _is_global(location: str) -> bool:
    """An empty location is ``global``: the preset's default."""
    return (str(location or "").strip().lower() or "global") == "global"


def vertex_key_models(location: str = "global") -> list[str]:
    """The Agent Platform models *location* serves, prefixed once: every one
    at ``global``, only the regional ones in one region."""
    everywhere = _is_global(location)
    return [google_model_id(model) for model, regional in AGENT_PLATFORM_MODELS if everywhere or regional]


def _vertex_key_starter_models(location: str = "global") -> list[str]:
    """The models chosen for a new Agent Platform row at *location*."""
    served = vertex_key_models(location)
    return [google_model_id(m) for m in AGENT_PLATFORM_STARTER_MODELS if google_model_id(m) in served]


def vertex_key_default_model(location: str = "global") -> str:
    """The model an Agent Platform row at *location* is checked and called
    with when nothing chosen can be: the first starter it serves."""
    starters = _vertex_key_starter_models(location)
    return starters[0] if starters else ""


def _vertex_key_serves(model: str, location: str = "global") -> bool:
    """False for a model Kazma knows *location* does not serve: a retired
    one (:data:`AGENT_PLATFORM_RETIRED`), or a ``global``-only one in one
    region. Either spelling (``gemini-x``, ``google/gemini-x``). A model
    this list has no word on (typed by hand, newer than the list) is not
    refused here: Google's answer says."""
    wanted = google_model_id(model)
    if wanted in {google_model_id(m) for m in AGENT_PLATFORM_RETIRED}:
        return False
    return _is_global(location) or not _vertex_key_needs_global(wanted)


def row_serves(entry: Mapping[str, Any] | None, model: str) -> bool:
    """Whether a provider row may be offered, checked or called with *model*
    as far as Kazma knows without asking: a Google Agent Platform row not
    with a model its location does not serve (:func:`_vertex_key_serves`);
    every other row with any model. ``ModelRegistry.get_visible_models``
    and ``probe_model_for`` ask it, so every reader of a row's models
    (the dropdowns, the check, the backup, the first-model picks) does."""
    if not entry or not is_vertex_key(entry):
        return True
    return _vertex_key_serves(model, str(entry.get("location") or ""))


def _vertex_key_needs_global(model: str) -> bool:
    """True for a listed model served at ``global`` alone (the 3.x ones)."""
    wanted = google_model_id(model)
    return any(google_model_id(m) == wanted and not regional for m, regional in AGENT_PLATFORM_MODELS)


def calls_vertex_with_adc(entry: Mapping[str, Any] | None) -> bool:
    """True for a Google row signed in with Application Default Credentials:
    it calls Agent Platform in one region, not AI Studio."""
    row = entry or {}
    preset = str(row.get("preset") or row.get("name") or "").strip().lower()
    return preset == "google" and str(row.get("google_mode") or "").strip().lower() == "vertex_ai"


def default_model_for_row(entry: Mapping[str, Any] | None, name: str = "") -> str:
    """The default model for a provider row: for a Google Agent Platform
    row, the first starter its location serves
    (:func:`vertex_key_default_model`); for a Google row signed in with
    Application Default Credentials, the first a region serves
    (:data:`GEMINI_MODELS`); else :func:`default_model_for` of *name* (or the
    row's own). Both presets' default, ``gemini-3.8-flash``, answers at
    ``global`` alone there: a row in one region handed a ``global`` model got
    a 404 (review of 4aaef44d1)."""
    row = entry or {}
    if is_vertex_key(row):
        return vertex_key_default_model(str(row.get("location") or "") or default_location(row))
    if calls_vertex_with_adc(row):
        return GEMINI_MODELS[0]
    return default_model_for(str(name or row.get("name") or ""))


def default_location(entry: Mapping[str, Any]) -> str:
    """The location a row without one is called at: ``global`` for a Google
    Agent Platform row (its preset's default), ``us-central1`` for Vertex AI
    through Application Default Credentials (its long-standing default)."""
    return "global" if is_vertex_key(entry) else "us-central1"


def is_vertex_key(preset_or_entry: Any) -> bool:
    """True for the Google Agent Platform (API key) preset, or a row of it."""
    if isinstance(preset_or_entry, str):
        pid = preset_or_entry.strip().lower()
    elif isinstance(preset_or_entry, Mapping):
        pid = str(preset_or_entry.get("preset") or preset_or_entry.get("name") or "").strip().lower()
    else:
        return False
    if pid == "vertex_key":
        return True
    return (PROVIDER_PRESETS.get(pid) or {}).get("auth") == "x-goog-api-key"


#: ``global``, or one region (``us-central1``, ``europe-west4``). Google's
#: multi-regions (``us``, ``eu``) are served on another host than
#: ``{location}-aiplatform.googleapis.com``, so they are refused rather than
#: sent to a host that does not exist.
_AGENT_PLATFORM_LOCATION = re.compile(r"global|[a-z]{2,20}-[a-z]{2,20}\d{1,2}")


def vertex_key_location_ok(location: str) -> bool:
    """Whether *location* is one Kazma builds an Agent Platform address for."""
    return _AGENT_PLATFORM_LOCATION.fullmatch(str(location or "").strip()) is not None


def vertex_key_base_url(project: str, location: str = "") -> str:
    """The OpenAI-compatible Agent Platform address for *project* and *location*.

    ``global`` (the default) is ``aiplatform.googleapis.com``. A region is
    ``{location}-aiplatform.googleapis.com``. The project must match the
    setup field's pattern and the location :func:`vertex_key_location_ok`,
    so neither can change the host. ``""`` when they do not: this never
    returns the AI Studio host.
    """
    from kazma_core.provider_setup import _field_ok

    project_id = str(project or "").strip()
    region = str(location or "").strip() or "global"
    if not _field_ok("project_id", project_id) or not vertex_key_location_ok(region):
        return ""
    if region == "global":
        host = "https://aiplatform.googleapis.com"
    else:
        host = f"https://{region}-aiplatform.googleapis.com"
    return f"{host}/v1/projects/{project_id}/locations/{region}/endpoints/openapi"


def vertex_key_from_environment() -> tuple[str, str, str]:
    """``(api_key, project_id, location)`` from the owner's process environment.

    The only read of ``VERTEX_API_KEY``, ``VERTEX_PROJECT_ID`` and
    ``VERTEX_LOCATION``. Only the owner's space reads them
    (:func:`kazma_core.spaces.connected_accounts.owners_environment`).
    Another space, and work bound to no space while Spaces is enforced (a
    loop over every provider, a sweep), read empty strings: a Google Agent
    Platform row never makes such work fail, and never lends it the
    owner's values. In-memory reads only.

    A provider row's call takes the key and project from here, never the
    location (:func:`vertex_key_call`: the row's own, ``global`` when
    blank). The location is for the bench scripts' ``--provider
    vertex-key``, which have no row.
    """
    from kazma_core.spaces.connected_accounts import owners_environment
    from kazma_core.spaces.scope import NoSpaceBound

    try:
        return (
            owners_environment("VERTEX_API_KEY").strip(),
            owners_environment("VERTEX_PROJECT_ID").strip(),
            owners_environment("VERTEX_LOCATION").strip(),
        )
    except NoSpaceBound:
        return ("", "", "")


def prepare_vertex_key_entry(entry: dict[str, Any]) -> bool:
    """Set a Google Agent Platform row's location and address from its own
    fields. False for any other row (left untouched).

    The location defaults to ``global``. The address is always the one
    :func:`vertex_key_base_url` builds from the row's project and location:
    a typed or stored address is not kept, so this preset cannot be pointed
    at AI Studio. Nothing comes from the environment: a row is saved and
    shown with what was typed, and ``VERTEX_*`` is read at call time only
    (:func:`vertex_key_call`).
    """
    if not is_vertex_key(entry):
        return False
    if not str(entry.get("location") or "").strip():
        entry["location"] = "global"
    entry["base_url"] = vertex_key_base_url(
        str(entry.get("project_id") or ""), str(entry.get("location") or ""),
    )
    if not str(entry.get("preset") or "").strip():
        entry["preset"] = "vertex_key"
    return True


@dataclass(frozen=True)
class VertexKeyCall:
    """What one call to a Google Agent Platform row sends.

    ``from_environment`` names the fields the owner's ``VERTEX_*`` filled
    (``api_key``, ``project_id``); empty when the row had them both. ``environment_print`` is a short digest of those values, for
    keeping a client built with them apart from one built without
    (never the values themselves).
    """

    api_key: str
    project_id: str
    location: str
    base_url: str
    from_environment: tuple[str, ...] = ()
    environment_print: str = ""


def vertex_key_call(entry: Mapping[str, Any] | None, api_key: str = "") -> VertexKeyCall:
    """The key, project, location and address a call to *entry* uses.

    *api_key* is the key the caller resolved (a typed one, the row's current
    one); else the row's. A blank key or project is filled from the owner's
    environment (:func:`vertex_key_from_environment`: the owner's space
    only); the location is always the row's, ``global`` when blank. The key
    the caller passed counts as the environment's when the row holds none
    and it is ``VERTEX_API_KEY`` itself (the registry resolved it there).
    Reads only: *entry* is never changed.
    """
    import hashlib

    row = entry or {}
    env_key, env_project, _env_location = vertex_key_from_environment()
    row_key = str(row.get("api_key") or "").strip()
    row_holds_key = bool(row_key or row.get("api_keys"))
    key = str(api_key or "").strip() or row_key
    used: list[str] = []
    taken: list[str] = []
    if not row_holds_key and env_key and (not key or key == env_key):
        key = env_key
        used.append("api_key")
        taken.append(env_key)
    project = str(row.get("project_id") or "").strip()
    if not project and env_project:
        project = env_project
        used.append("project_id")
        taken.append(env_project)
    # The row's own location, else global: what the save writes
    # (:func:`prepare_vertex_key_entry`) and what Settings shows. Never
    # ``VERTEX_LOCATION``: every row is saved or read with a location, so a
    # call filled from it was one a check of the same values could not make
    # (review of 4aaef44d1). The bench scripts still read it.
    location = str(row.get("location") or "").strip() or "global"
    stamp = ""
    if taken:
        stamp = hashlib.sha256("\x00".join([*used, *taken]).encode("utf-8")).hexdigest()[:16]
    return VertexKeyCall(
        api_key=key, project_id=project, location=location,
        base_url=vertex_key_base_url(project, location),
        from_environment=tuple(used), environment_print=stamp,
    )


# ══════════════════════════════════════════════════════════════════════════
# Capabilities — declared, not inferred
# ══════════════════════════════════════════════════════════════════════════
#
# Phase 2 of docs/plans/PROVIDER_LAYER_PLAN.md.
#
# Every provider difference that has broken Kazma was a difference the preset
# could not express, so it lived as an `if` in the transport instead: ~40
# vendor branches in llm_provider.py and hostname exemptions in url_utils.py.
# Three providers 404'd on every call because the API version was guessed
# rather than declared, and one rejected the `developer` role with nothing
# anywhere saying it would.
#
# `None` means NOT VERIFIED, and it is a first-class value here. Writing
# `"tools": True` for a provider nobody has tested would trade one silent
# assumption for another wearing a schema; the UI shows unknowns as unknown,
# and `scripts/provider_conformance.py --live` is how a None becomes a bool.

#: Applied to every provider unless overridden below.
CAPABILITY_DEFAULTS: dict[str, object] = {
    # Which wire format the client speaks. Not a vendor name: several
    # providers share "openai" and differ only in data.
    "api_style": "openai",
    # The role name used for the system turn. OpenAI now also accepts
    # "developer"; Z.AI rejects it outright with 400.
    "system_role": "system",
    "supports": {"tools": None, "streaming": None, "json_mode": None, "vision": None},
    "max_context": None,
}

#: Only what is known. An entry here is either structural (the adapter that
#: serves it) or measured — never assumed.
#: The wire format (``api_style``) is the catalog's (``PROVIDER_PRESETS``).
CAPABILITY_OVERRIDES: dict[str, dict[str, object]] = {
    # Measured 2026-09-13 by scripts/provider_conformance.py against
    # glm-5.3: chat, system turn and tool calling all pass. `developer` is
    # rejected with `400 Incorrect role information`, so system_role is not a
    # default here — it is a finding.
    "zai": {
        "system_role": "system",
        "supports": {"tools": True, "streaming": None, "json_mode": None, "vision": None},
    },
    # Measured 2026-09-13 against a local ollama serving mistral:7b — model
    # list, chat, system turn and tool calling all pass. Tool support here is
    # per-model in practice (a model without a tool template will refuse), so
    # this records what the *endpoint* accepts, which is the question the
    # transport asks.
    "ollama": {
        "system_role": "system",
        "supports": {"tools": True, "streaming": None, "json_mode": None, "vision": None},
    },
    # Measured 2026-09-13 pinned to `openai/gpt-4o-mini`: model list, chat,
    # system turn and tool calling all pass.
    #
    # The first run failed system_turn and tool_call and was NOT recorded. It
    # had auto-picked `inference-net/schematron-v2-turbo`, a niche model that
    # ignores the system turn and whose upstream serves no tool endpoint —
    # OpenRouter itself answered correctly, with
    # `No endpoints found that support tool use`. OpenRouter routes to hundreds
    # of models and tool support is per-model, so what this records is that the
    # *endpoint* speaks tools when the chosen model does, which is the question
    # the transport asks.
    "openrouter": {
        "system_role": "system",
        "supports": {"tools": True, "streaming": None, "json_mode": None, "vision": None},
    },
}


def capabilities(provider: str) -> dict[str, object]:
    """Declared capabilities for *provider*, with unknowns as ``None``.

    Always returns the full shape, so callers never branch on a missing key.
    """
    merged: dict[str, object] = {
        "api_style": CAPABILITY_DEFAULTS["api_style"],
        "system_role": CAPABILITY_DEFAULTS["system_role"],
        "supports": dict(CAPABILITY_DEFAULTS["supports"]),  # type: ignore[arg-type]
        "max_context": CAPABILITY_DEFAULTS["max_context"],
    }
    preset = PROVIDER_PRESETS.get(provider.lower()) or {}
    if preset.get("api_style"):
        merged["api_style"] = preset["api_style"]
    override = CAPABILITY_OVERRIDES.get(provider.lower(), {})
    for key, value in override.items():
        if key == "supports" and isinstance(value, dict):
            merged["supports"].update(value)  # type: ignore[union-attr]
        else:
            merged[key] = value
    return merged


#: The model to use for a provider when NOTHING else has said which.
#:
#: This is data about a vendor -- "openai's everyday chat model is called
#: gpt-6.1-terra" -- and belongs in one place: the catalog's ``default_model``. It lived in two: an inline dict
#: in `model_registry` (5 providers) and `_FALLBACK_CHAT_MODEL` in
#: `runtime/model_switch` (8). They had already drifted; the registry copy
#: was missing xai, openrouter and mistral, so the same question got
#: different answers depending on which code path asked it.
#:
#: What does NOT belong anywhere is a bare `or "gpt-4o-mini"` as a universal
#: last resort. That is not a default, it is a guess that an unconfigured
#: install should dial OpenAI -- and on an install with no OpenAI key it
#: produced a 401 that looked like a broken provider rather than an empty
#: setting. Ask this map for the provider IN HAND; if the provider is not
#: known, the answer is "" and the caller must say so out loud.
DEFAULT_MODEL_FOR: dict[str, str] = {
    pid: str(meta["default_model"]) for pid, meta in PROVIDER_PRESETS.items() if meta.get("default_model")
}


def default_model_for(provider: str) -> str:
    """The vendor default for *provider*, or "" when we do not know.

    Empty is a real answer and callers must handle it. Substituting some
    other vendor's model because this one is unknown is how an install ends
    up reporting a model it is not running.
    """
    return DEFAULT_MODEL_FOR.get((provider or "").strip().lower(), "")
