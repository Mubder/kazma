"""Kazma Provider Discovery — Multi-provider model discovery engine.

Provides strict, explicit routing for LM Studio, Ollama, and
Custom/Cloud endpoints. No generic fallback arrays.

Usage:
    models = await discover_models("ollama")
    models = await discover_models("lm-studio", base_url="http://localhost:1234/v1")
    health = await check_ollama_health()
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

import httpx

from kazma_core.url_utils import normalize_provider_url
from kazma_core.http_tls import shared_ssl_context

__all__ = ["ProviderInfo", "check_ollama_health", "discover_custom_models", "discover_lm_studio_models", "discover_models", "discover_ollama_models", "get_active_local_models", "get_model_base_url", "pull_ollama_model"]

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────

_OLLAMA_BASE = "http://127.0.0.1:11434"
_OLLAMA_TAGS_URL = f"{_OLLAMA_BASE}/api/tags"
_LM_STUDIO_DEFAULT_URL = "http://127.0.0.1:1234/v1"
_TIMEOUT = 3.0


# ── Data model ─────────────────────────────────────────────────────────


@dataclass
class ProviderInfo:
    """A discovered provider with its available models."""

    name: str
    label: str
    base_url: str
    models: list[str] = field(default_factory=list)
    online: bool = False
    error: str | None = None


# ══════════════════════════════════════════════════════════════════════════
# Provider-specific discovery
# ══════════════════════════════════════════════════════════════════════════


def _ollama_base_from_registry() -> str | None:
    """Return the configured Ollama provider base URL, or None.

    Reads the provider entry from the model registry so WSL/remote servers
    (where 127.0.0.1 is NOT the Windows host) can point Ollama discovery at
    the real daemon address. Falls back to None → the default local URL.
    """
    try:
        from kazma_core.model_registry import get_model_registry

        entry = get_model_registry().get_provider("ollama")
        url = str((entry or {}).get("base_url", "")).strip()
        return url or None
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Ollama base resolution failed, using default: %s", exc)
        return None


def _ollama_native_base(base_url: str | None) -> str:
    """Resolve the Ollama native base URL (no /v1 suffix)."""
    if base_url:
        url = base_url.strip().rstrip("/")
        if url.endswith("/v1"):
            url = url[:-3].rstrip("/")
        if url:
            return url
    return _OLLAMA_BASE


async def discover_ollama_models(base_url: str | None = None) -> ProviderInfo:
    """Discover models from the local Ollama daemon.

    Queries {base}/api/tags and strips :latest suffixes.

    Args:
        base_url: Optional override (e.g. "http://host:11434/v1"). Defaults to
            the configured Ollama provider URL, then 127.0.0.1:11434.

    Returns:
        ProviderInfo with model list (e.g. ["ollama/llama3.2", "ollama/qwen2.5"]).
    """
    base = _ollama_native_base(base_url or _ollama_base_from_registry())
    tags_url = f"{base}/api/tags"
    info = ProviderInfo(
        name="ollama",
        label="Ollama",
        base_url=f"{base}/v1",
    )

    # SSRF guard: this computer or the owner's network, else a public address
    # (security.ssrf.check_model_server_url); never cloud metadata.
    try:
        from kazma_core.security.ssrf import SSRFError, check_model_server_url
        await asyncio.to_thread(check_model_server_url, tags_url)
    except SSRFError as exc:
        logger.warning("discover_ollama_models: SSRF blocked %r: %s", tags_url, exc)
        info.error = f"SSRF blocked: {exc}"
        return info
    except Exception as exc:
        logger.warning("discover_ollama_models: SSRF validation unavailable — blocking request for safety: %s", exc)
        info.error = "SSRF validation unavailable"
        return info

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT, connect=2.0), verify=shared_ssl_context()) as client:
            resp = await client.get(tags_url)
            resp.raise_for_status()
            data = resp.json()

        raw_models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]

        # Clean: strip :latest suffix
        cleaned = []
        for m in raw_models:
            if ":" in m:
                tag = m.split(":")[-1]
                if tag == "latest":
                    m = m.rsplit(":", 1)[0]
            cleaned.append(f"ollama/{m}")

        info.models = cleaned
        info.online = True
        logger.info("Discovered Ollama: %d models", len(cleaned))

    except httpx.ConnectError:
        info.error = f"Ollama not running at {base}"
        logger.debug("Ollama offline: %s", info.error)

    except httpx.TimeoutException:
        info.error = "Ollama timed out"
        logger.debug("Ollama timed out")

    except httpx.HTTPStatusError as e:
        info.error = f"Ollama HTTP {e.response.status_code}"
        logger.debug("Ollama HTTP error: %s", info.error)

    except Exception as e:
        info.error = str(e)[:120]
        logger.debug("Ollama error: %s", info.error)

    return info


async def discover_lm_studio_models(
    base_url: str | None = None,
) -> ProviderInfo:
    """Discover models from LM Studio (or any OpenAI-compatible server).

    Queries {base_url}/models and extracts model IDs.

    Args:
        base_url: The base URL (default http://localhost:1234/v1).
            Auto-normalized: scheme added, /v1 FORCED if missing.

    Returns:
        ProviderInfo with model list (e.g. ["openai/local-model"]).
    """
    url = normalize_provider_url(base_url or _LM_STUDIO_DEFAULT_URL)

    # HARD ENFORCE: /v1 suffix for OpenAI-compatible endpoints
    if url and not url.rstrip("/").endswith("/v1"):
        url = url.rstrip("/") + "/v1"

    info = ProviderInfo(
        name="lm_studio",
        label="LM Studio",
        base_url=url,
    )

    # Build the models endpoint: /v1/models
    models_url = f"{url}/models"

    # SSRF guard: this computer or the owner's network, else a public address
    # (security.ssrf.check_model_server_url); never cloud metadata.
    try:
        from kazma_core.security.ssrf import SSRFError, check_model_server_url
        await asyncio.to_thread(check_model_server_url, models_url)
    except SSRFError as exc:
        logger.warning("discover_lm_studio_models: SSRF blocked %r: %s", models_url, exc)
        return info
    except Exception as exc:
        logger.warning("discover_lm_studio_models: SSRF validation unavailable — blocking request for safety: %s", exc)
        logger.debug("SSRF validation exception details:", exc_info=True)
        return info

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT, connect=2.0), verify=shared_ssl_context()) as client:
            resp = await client.get(models_url)
            resp.raise_for_status()
            data = resp.json()

        raw_models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]

        info.models = [f"openai/{m}" for m in raw_models]
        info.online = True
        logger.info("Discovered LM Studio (%s): %d models", url, len(info.models))

    except httpx.ConnectError:
        info.error = "LM Studio not running"
        logger.debug("LM Studio offline: %s", info.error)

    except httpx.TimeoutException:
        info.error = "LM Studio timed out"

    except httpx.HTTPStatusError as e:
        info.error = f"LM Studio HTTP {e.response.status_code}"

    except Exception as e:
        info.error = str(e)[:120]

    return info


async def discover_custom_models(base_url: str) -> ProviderInfo:
    """Discover models from a custom OpenAI-compatible endpoint.

    Args:
        base_url: The endpoint base URL (auto-normalized).

    Returns:
        ProviderInfo with model list.
    """
    url = normalize_provider_url(base_url)
    info = ProviderInfo(
        name="custom",
        label="Custom",
        base_url=url,
    )

    models_url = f"{url}/models"

    # SSRF guard: this computer or the owner's network, else a public address
    # (security.ssrf.check_model_server_url); never cloud metadata.
    try:
        from kazma_core.security.ssrf import SSRFError, check_model_server_url
        await asyncio.to_thread(check_model_server_url, models_url)
    except SSRFError as exc:
        logger.warning("discover_custom_models: SSRF blocked %r: %s", models_url, exc)
        return info
    except Exception as exc:
        logger.warning("discover_custom_models: SSRF validation unavailable — blocking request for safety: %s", exc)
        logger.debug("SSRF validation exception details:", exc_info=True)
        return info

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT, connect=2.0), verify=shared_ssl_context()) as client:
            resp = await client.get(models_url)
            resp.raise_for_status()
            data = resp.json()

        raw_models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]

        info.models = raw_models
        info.online = True
        logger.info("Discovered Custom (%s): %d models", url, len(raw_models))

    except Exception as e:
        info.error = str(e)[:120]

    return info


# ══════════════════════════════════════════════════════════════════════════
# Unified discovery entry point
# ══════════════════════════════════════════════════════════════════════════


async def discover_models(
    provider: str,
    base_url: str | None = None,
    api_key: str | None = None,
) -> ProviderInfo:
    """Discover models from a specific provider.

    Routes to the correct discovery function based on provider name.
    Built-in providers (openai, anthropic, deepseek, google, xai, openrouter)
    call /v1/models on their base_url with the api_key in auth headers.

    Args:
        provider: Provider key (openai, deepseek, ollama, custom, etc.)
        base_url: Optional override URL.
        api_key:  Optional API key for authenticated providers.

    Returns:
        ProviderInfo with discovered models.
    """
    provider = provider.lower().strip()

    if provider == "ollama":
        return await discover_ollama_models(base_url)

    if provider in ("lm-studio", "lm_studio", "lmstudio"):
        return await discover_lm_studio_models(base_url)

    # All known providers + custom: fetch /v1/models with auth
    if base_url:
        return await _discover_openai_compatible(base_url, api_key, provider)

    return ProviderInfo(
        name=provider,
        label=provider.title(),
        base_url="",
        error=f"No base_url for provider '{provider}'",
    )


async def _discover_openai_compatible(base_url: str, api_key: str | None, provider: str) -> ProviderInfo:
    """Discover models from any OpenAI-compatible /v1/models endpoint."""
    import httpx

    url = f"{base_url.rstrip('/')}/models"
    # SSRF guard: this computer or the owner's network, else a public address
    # (security.ssrf.check_model_server_url); never cloud metadata. The old
    # private-address opt-in let every address through, metadata too.
    from kazma_core.security.ssrf import SSRFError, check_model_server_url

    try:
        await asyncio.to_thread(check_model_server_url, url)
    except (SSRFError, ValueError) as exc:
        return ProviderInfo(
            name=provider, label=provider.title(), base_url=base_url, error=str(exc),
        )

    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False, verify=shared_ssl_context()) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code in (200, 401):
                # 401 with valid key often means the endpoint requires /v1 prefix already
                if resp.status_code == 401 and "/v1/v1" in url:
                    url = url.replace("/v1/v1", "/v1")
                    resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            # Check for API-level errors (some providers return 200 with error body)
            if "error" in data:
                error_msg = data["error"]
                if isinstance(error_msg, dict):
                    error_msg = error_msg.get("message", str(error_msg))
                return ProviderInfo(
                    name=provider, label=provider.title(), base_url=base_url,
                    error=f"API error: {error_msg}",
                )

            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            if not models:
                return ProviderInfo(
                    name=provider, label=provider.title(), base_url=base_url,
                    error="No models returned. Check your API key.",
                )
            return ProviderInfo(
                name=provider,
                label=provider.title(),
                base_url=base_url,
                models=models,
                online=True,
            )
    except httpx.ConnectError:
        return ProviderInfo(name=provider, label=provider.title(), base_url=base_url, error="Connection refused")
    except httpx.HTTPStatusError as e:
        # Try to extract detailed error from response body
        try:
            body = e.response.json()
            if "error" in body:
                err = body["error"]
                if isinstance(err, dict):
                    err = err.get("message", str(err))
                return ProviderInfo(name=provider, label=provider.title(), base_url=base_url, error=f"HTTP {e.response.status_code}: {err}")
        except Exception as exc:
            logger.debug("Error response body parse failed: %s", exc)
        return ProviderInfo(name=provider, label=provider.title(), base_url=base_url, error=f"HTTP {e.response.status_code}")
    except Exception as e:
        return ProviderInfo(name=provider, label=provider.title(), base_url=base_url, error=str(e))

    # Unknown provider — try all concurrently
    logger.warning("Unknown provider '%s', probing all", provider)
    results = await asyncio.gather(
        discover_ollama_models(),
        discover_lm_studio_models(base_url),
        return_exceptions=True,
    )

    # Merge results
    merged = ProviderInfo(name="all", label="All Providers", base_url="")
    for r in results:
        if isinstance(r, ProviderInfo) and r.online:
            merged.models.extend(r.models)
            merged.online = True

    if not merged.models:
        merged.error = "No providers responded"

    return merged


# ══════════════════════════════════════════════════════════════════════════
# Ollama health check
# ══════════════════════════════════════════════════════════════════════════


async def check_ollama_health(base_url: str | None = None) -> dict[str, Any]:
    """Check if Ollama is running and responsive.

    Pings {base}/api/tags with a short timeout.

    Args:
        base_url: Optional override. Defaults to the configured Ollama
            provider URL, then 127.0.0.1:11434.

    Returns:
        Dict with "online" (bool), "models" (int), "error" (str|None).
    """
    base = _ollama_native_base(base_url or _ollama_base_from_registry())
    tags_url = f"{base}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0), verify=shared_ssl_context()) as client:
            resp = await client.get(tags_url)
            resp.raise_for_status()
            data = resp.json()

        model_count = len(data.get("models", []))
        logger.info("Ollama health check: online, %d models", model_count)
        return {"online": True, "models": model_count, "error": None}

    except httpx.ConnectError:
        return {"online": False, "models": 0, "error": f"Connection refused at {base}"}

    except httpx.TimeoutException:
        return {"online": False, "models": 0, "error": "Timed out"}

    except Exception as e:
        return {"online": False, "models": 0, "error": str(e)[:120]}


# ══════════════════════════════════════════════════════════════════════════
# Ollama pull (background task)
# ══════════════════════════════════════════════════════════════════════════


#: Waiter threads of pulls still running, by pid (removed as each ends).
_pull_waiters: dict[int, threading.Thread] = {}
#: The processes of those pulls, by pid: while one runs no other starts.
_pulls_running: dict[int, Any] = {}
_pull_waiters_lock = threading.Lock()

#: What a pull asked while another runs is told.
PULL_BUSY = "Another model is being pulled; wait for it to finish."


def _record_pull_end(proc: Any, result: dict[str, Any]) -> None:
    """Wait for an ``ollama pull`` and record its ending in *result*."""
    try:
        code = proc.wait()
    except Exception as exc:  # noqa: BLE001 -- the ending is recorded either way
        logger.warning("Ollama pull wait failed: model=%s: %s", result.get("model"), exc)
        result.update(status="error", error=f"could not wait for the pull: {str(exc)[:120]}")
        return
    finally:
        with _pull_waiters_lock:
            _pull_waiters.pop(getattr(proc, "pid", None), None)
            _pulls_running.pop(getattr(proc, "pid", None), None)
    if code == 0:
        result["status"] = "pulled"
        logger.info("Ollama pull finished: model=%s", result.get("model"))
    else:
        result.update(status="error", error=f"ollama pull exited with code {code}")
        logger.warning("Ollama pull failed: model=%s code=%s", result.get("model"), code)


def _start_pull(model: str) -> dict[str, Any] | None:
    """Start ``ollama pull`` *model* unless another pull runs; the result
    the pulls list shows, or None while one runs. One at a time
    (2026-12): every pull is a process of its own that fills the disk with
    a model, and any signed-in role started as many as it asked for.
    Blocking (it starts the process)."""
    import subprocess

    from kazma_core.security.child_env import tool_child_env

    with _pull_waiters_lock:
        if any(proc.poll() is None for proc in _pulls_running.values()):
            return None
        # No pipes (audit 2026-10-26 AUD-037): stdout/stderr were PIPEs that
        # nothing read, so once Ollama's progress output filled the buffer
        # the pull blocked for good and the UI said "pulling" forever.
        proc = subprocess.Popen(
            ["ollama", "pull", model], env=tool_child_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result: dict[str, Any] = {"status": "pulling", "model": model, "pid": proc.pid}
        # The returned dict is the one the pulls list shows: a waiter thread
        # records how the pull ended in it (kept in _pull_waiters until then).
        waiter = threading.Thread(
            target=_record_pull_end, args=(proc, result), name=f"ollama-pull-{proc.pid}", daemon=True,
        )
        _pull_waiters[proc.pid] = waiter
        _pulls_running[proc.pid] = proc
    waiter.start()
    return result


async def pull_ollama_model(model: str) -> dict[str, Any]:
    """Pull a model via `ollama pull` as an async subprocess.

    Runs in the background — does NOT block the event loop.

    Args:
        model: Model name (e.g. "llama3.2", "qwen2.5-coder:7b").

    Returns:
        Dict with "status", "model", "pid", and optionally "error".
    """
    if not model or not model.strip():
        return {"status": "error", "model": model, "error": "Empty model name"}

    model = model.strip()

    try:
        # Windows: the server's SelectorEventLoop (psycopg compat) cannot
        # host asyncio subprocesses — start Ollama via a worker thread
        # (Popen is non-blocking; the pull continues in the background).
        result = await asyncio.to_thread(_start_pull, model)
        if result is None:
            return {"status": "busy", "model": model, "error": PULL_BUSY}
        logger.info("Ollama pull started: model=%s pid=%d", model, result["pid"])
        return result

    except FileNotFoundError:
        return {
            "status": "error",
            "model": model,
            "error": "ollama command not found — is Ollama installed?",
        }

    except Exception as e:
        return {
            "status": "error",
            "model": model,
            "error": str(e)[:120],
        }


# ══════════════════════════════════════════════════════════════════════════
# Backward-compatible helpers
# ══════════════════════════════════════════════════════════════════════════


async def get_active_local_models(
    custom_providers: list[dict[str, Any]] | None = None,
) -> dict[str, list[ProviderInfo]]:
    """Discover all active local LLM providers (backward-compatible).

    Probes Ollama and LM Studio concurrently.

    Returns:
        Dict with "online" and "offline" lists of ProviderInfo.
    """
    results = await asyncio.gather(
        discover_ollama_models(),
        discover_lm_studio_models(),
        return_exceptions=True,
    )

    online: list[ProviderInfo] = []
    offline: list[ProviderInfo] = []

    for r in results:
        if isinstance(r, ProviderInfo):
            if r.online:
                online.append(r)
            else:
                offline.append(r)
        elif isinstance(r, Exception):
            logger.warning("Provider probe raised: %s", r)

    return {"online": online, "offline": offline}


async def get_model_base_url(model_name: str) -> str | None:
    """Resolve a model string to its provider base URL.

    Args:
        model_name: "ollama/llama3.2" or "openai/local-model".

    Returns:
        Base URL string, or None if not found.
    """
    if "/" in model_name:
        prefix = model_name.split("/")[0]
        if prefix == "ollama":
            base = _ollama_native_base(_ollama_base_from_registry())
            return f"{base}/v1"
        if prefix == "openai":
            return "https://api.openai.com/v1"

    # Probe all
    discovered = await get_active_local_models()
    for provider in discovered["online"]:
        for m in provider.models:
            if m == model_name or m.endswith(f"/{model_name}"):
                return provider.base_url

    return None
