"""LLM Provider — OpenAI-compatible API client for Kazma.

Connects to any OpenAI-compatible endpoint (OpenAI, LM Studio, Ollama,
LiteLLM, vLLM, etc.) using httpx. No SDK dependency required.

Usage:
    provider = LLMProvider(config)
    response = await provider.chat(messages, tools=tools)
    # response["content"] = text response
    # response["tool_calls"] = list of tool calls (if any)
    # response["usage"] = {prompt_tokens, completion_tokens, total_tokens}
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import weakref
from dataclasses import dataclass, field
from typing import Any

import httpx

from kazma_core.llm_stream import GenerationClock, StreamDelta, answer_deltas, tool_delta_size
from kazma_core.reasoning_text import (
    ThinkFilter,
    split_reasoning,
    text_of_parts,
    thinking_of_parts,
    thinking_text,
)
from kazma_core.token_usage import cache_write_tokens, token_counts
from kazma_core.url_utils import get_dummy_api_key, normalize_model_name, normalize_provider_url

__all__ = [
    "LLMConfig",
    "LLMError",
    "LLMProvider",
    "LLMResponse",
    "StreamDelta",
    "ToolCall",
    "cost_from_usage",
    "hoist_system_messages",
    "retry_after_seconds",
]

logger = logging.getLogger(__name__)

#: The reasoning efforts ``chat(reasoning=...)`` passes to an endpoint that
#: takes them (DeepSeek's own API: ``reasoning_effort``, its default "high").
#: ``"off"`` is the other value: thinking turned off.
REASONING_EFFORTS = ("low", "high", "max")
#: The body fields a reasoning switch adds: DeepSeek's ``thinking`` and
#: ``reasoning_effort``, Qwen's ``enable_thinking``, Google's
#: ``reasoning_effort`` and ``extra_body`` (its thinking budget).
_REASONING_FIELDS = ("thinking", "reasoning_effort", "enable_thinking", "extra_body")


def is_deepseek_api(base_url: str) -> bool:
    """True for DeepSeek's own API, whose reasoning switch Kazma knows
    (``thinking`` / ``reasoning_effort``)."""
    from urllib.parse import urlparse

    host = (urlparse(str(base_url or "")).hostname or "").lower()
    return host == "deepseek.com" or host.endswith(".deepseek.com")


def _is_qwen_api(base_url: str) -> bool:
    """True for Qwen's API on Alibaba Cloud Model Studio, any region's address
    (``dashscope*.aliyuncs.com``, ``*.qwencloudapi.com``): its switch is
    ``enable_thinking`` (the memory plan's finding 12). It has no effort
    level Kazma knows: only ``"off"`` reaches it."""
    from urllib.parse import urlparse

    host = (urlparse(str(base_url or "")).hostname or "").lower()
    return ((host.startswith("dashscope") and host.endswith(".aliyuncs.com"))
            or host == "qwencloudapi.com" or host.endswith(".qwencloudapi.com"))


#: Model Studio's explicit context cache holds a marked prefix of at least
#: 1,024 tokens for five minutes; a shorter one is not cached, so a system
#: message under this many characters is not marked.
_QWEN_CACHE_MIN_CHARS = 3000
#: The model families the cache was measured on (a dated or longer name of one
#: too); another model on Model Studio may refuse a system message that is a
#: list of parts.
_QWEN_CACHE_MODELS = ("qwen3.8-flash", "qwen3.7-plus")


def _with_qwen_cache_marker(messages: list[dict[str, Any]], *, model: str,
                            tools: Any = None) -> list[dict[str, Any]]:
    """*messages* with the leading system message marked for Model Studio's
    explicit context cache (``cache_control``, the memory plan's W4 pilot,
    2026-11-23). Measured on qwen3.8-flash with the deep pass's system prompt:
    the implicit cache served 1,024 of its 1,623 tokens, the marked one all
    1,377 of the system text from the second call on; a cache hit is billed at
    about a tenth of an input token and the write at 125 % of one.

    Only for a background call of the deep pass's shape -- one system and one
    user message, no tools -- which repeats its instructions call after call:
    a chat's system message changes within the five minutes, and each change
    is a write (the review of W4, 2026-11-24). ``KAZMA_PROMPT_CACHE=0`` turns
    it off with the rest of the prompt cache."""
    from kazma_core.prompt_cache import prompt_cache_enabled

    if (tools or [m.get("role") for m in messages] != ["system", "user"]
            or not str(model or "").lower().startswith(_QWEN_CACHE_MODELS) or not prompt_cache_enabled()):
        return messages
    first = messages[0]
    content = first.get("content")
    if not isinstance(content, str) or len(content) < _QWEN_CACHE_MIN_CHARS:
        return messages
    marked = {**first, "content": [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]}
    return [marked, *messages[1:]]


def _is_google_api(base_url: str) -> bool:
    """True for Google's OpenAI-compatible endpoints: Agent Platform (Vertex
    AI, ``aiplatform.googleapis.com`` and its regions) and AI Studio
    (``generativelanguage.googleapis.com``)."""
    from urllib.parse import urlparse

    host = (urlparse(str(base_url or "")).hostname or "").lower()
    if host in ("aiplatform.googleapis.com", "generativelanguage.googleapis.com"):
        return True
    # A region's endpoint, ``us-central1-aiplatform.googleapis.com``: one
    # label of googleapis.com that ends in "-aiplatform".
    label, dot, domain = host.partition(".")
    return bool(dot) and domain == "googleapis.com" and label.endswith("-aiplatform")


def _google_thinking(reasoning: str) -> dict[str, Any]:
    """The body fields that ask a Gemini model on Google's OpenAI-compatible
    endpoint for *reasoning* (the recall fixes plan's B1b, measured on Agent
    Platform 2026-12-02): an effort is ``reasoning_effort`` (``low``,
    ``high``, ``max``); ``off`` is a thinking budget of 0, which the 2.5
    models and gemini-3.1-flash-lite honour and gemini-3.8-flash takes as its
    lowest level (it refuses ``minimal`` and has no off). Google refuses
    ``reasoning_effort: none``."""
    if reasoning == "off":
        return {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}
    if reasoning in REASONING_EFFORTS:
        return {"reasoning_effort": reasoning}
    return {}


def _is_openai_api(base_url: str) -> bool:
    """True for OpenAI's own API (not an OpenAI-compatible one)."""
    from urllib.parse import urlparse

    return (urlparse(str(base_url or "")).hostname or "").lower() == "api.openai.com"


def _header_dict(value: Any) -> dict[str, str]:
    """Headers from a provider row: names and values as text, an empty name
    dropped, and nothing that could split a header line."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, str] = {}
    for name, val in value.items():
        n, v = str(name or "").strip(), str(val if val is not None else "")
        if n and not any(c in n + v for c in "\r\n"):
            out[n] = v
    return out


def _http_status_is_transient(status_code: int | None) -> bool:
    """True for 429 / 5xx (AGENTS.md §3). None = no HTTP response (network)."""
    if status_code is None:
        return True
    try:
        sc = int(status_code)
    except (TypeError, ValueError):
        return False
    return sc == 429 or sc >= 500


def _inband_stream_error_is_transient(err: Any, msg: str) -> bool:
    """Classify a LiteLLM-style in-band SSE ``{"error": …}`` (audit M-2)."""
    if isinstance(err, dict):
        raw = err.get("status") or err.get("code") or err.get("status_code")
        try:
            return _http_status_is_transient(int(raw))
        except (TypeError, ValueError):
            raw_s = str(raw or "").lower()
            if any(tok in raw_s for tok in ("429", "rate", "overloaded", "unavailable", "timeout")):
                return True
    low = (msg or "").lower()
    return any(
        tok in low
        for tok in (
            "429", "rate limit", "overloaded", "timeout",
            "503", "502", "500", "connection", "temporarily",
        )
    )


def hoist_system_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move system/developer messages to the head of the message list.

    Kazma injects ``role: system`` notes mid-conversation (INTENT ENGINE plan
    notes, iteration budget nudges, mission patches). Cloud providers accept
    them anywhere, but strict local chat templates (LM Studio / llama.cpp
    Qwen3) raise ``System message must be at the beginning`` when a system
    message appears after the first user message.

    When prompt-cache packing is on (default), stable identity/personality
    is merged into one prefix message and per-turn notes into a second
    blob so OpenAI/Gemini/Anthropic prefix caches can hit. Kill-switch:
    ``KAZMA_PROMPT_CACHE=0`` restores the legacy flatten (no merge).
    """
    from kazma_core.prompt_cache import pack_system_messages, prompt_cache_enabled

    if prompt_cache_enabled():
        return pack_system_messages(messages)
    head = [
        m for m in messages
        if isinstance(m, dict) and m.get("role") in ("system", "developer")
    ]
    rest = [
        m for m in messages
        if not (isinstance(m, dict) and m.get("role") in ("system", "developer"))
    ]
    return head + rest


#: Request fields a model refused, by (endpoint, model): every later request
#: to it is sent without them (providers stage 1, 2026-11-08). OpenAI's
#: reasoning models (o-series, GPT-5) refuse ``max_tokens`` and any
#: temperature but the default; Kazma sent both on every call.
_PARAM_FIXES: dict[tuple[str, str], frozenset[str]] = {}
_PARAM_FIXES_LOCK = threading.Lock()


def _param_fix_key(base_url: str, model: str) -> tuple[str, str]:
    return (str(base_url or "").rstrip("/").lower(), str(model or "").strip().lower())


def _param_fixes_for(base_url: str, model: str) -> frozenset[str]:
    """The fixes a model needed before (:data:`_PARAM_FIXES`)."""
    with _PARAM_FIXES_LOCK:
        return _PARAM_FIXES.get(_param_fix_key(base_url, model), frozenset())


def _remember_param_fix(base_url: str, model: str, fix: str) -> None:
    key = _param_fix_key(base_url, model)
    with _PARAM_FIXES_LOCK:
        _PARAM_FIXES[key] = _PARAM_FIXES.get(key, frozenset()) | {fix}


def _refused_parameter(status_code: int, detail: str) -> str | None:
    """The fix a 400 asks for, by what it names: ``max_completion_tokens``
    (``max_tokens`` refused) or ``no_temperature`` (only the default taken)."""
    if status_code not in (400, 422):
        return None
    d = str(detail or "").lower()
    if "max_completion_tokens" in d and "max_tokens" in d:
        return "max_completion_tokens"
    if "temperature" in d and any(w in d for w in (
        "unsupported", "not supported", "does not support", "only the default",
    )):
        return "no_temperature"
    return None


def _apply_param_fixes(payload: dict[str, Any], fixes: frozenset[str] | set[str], *, openai_api: bool = False) -> None:
    """Rename or drop the fields a model refuses, in place. OpenAI's own API
    takes ``max_completion_tokens`` for every chat model (``max_tokens`` is
    its deprecated name), so it is sent there from the first request."""
    if ("max_completion_tokens" in fixes or openai_api) and "max_tokens" in payload:
        payload["max_completion_tokens"] = payload.pop("max_tokens")
    if "no_temperature" in fixes:
        payload.pop("temperature", None)


def _numbers(usage: Any) -> Any:
    """*usage* with a count written as text ("100") as its number, one level
    down too: some proxies answer so, and a call billed at $0 is not free."""
    if not isinstance(usage, dict):
        return usage
    return {k: (int(v) if isinstance(v, str) and v.strip().isdecimal() else
                _numbers(v) if isinstance(v, dict) else v) for k, v in usage.items()}


def cost_from_usage(
    usage: dict[str, Any] | None,
    *,
    input_cost_per_1m: float,
    output_cost_per_1m: float,
    cached_input_cost_per_1m: float | None = None,
    cache_read_multiplier: float = 0.1,
    cache_write_multiplier: float = 1.25,
) -> float:
    """USD from token usage, whatever the provider's shape (the one reading,
    :func:`kazma_core.token_usage.token_counts`).

    Prompt tokens served from the cache bill at *cached_input_cost_per_1m*
    (the owner's cached price, or the model's known one), else at
    ``cache_read_multiplier`` of the input price; prompt tokens written to the
    cache at ``cache_write_multiplier``. DeepSeek's ``prompt_cache_hit_tokens``
    were billed at the full input price, and Anthropic's cached tokens, which
    its ``input_tokens`` leaves out, were taken out of the uncached ones: a
    long cached prompt cost almost nothing on the page (2026-11-25).
    """
    usage = _numbers(usage)
    counts = token_counts(usage)
    cached_price = (
        input_cost_per_1m * cache_read_multiplier
        if cached_input_cost_per_1m is None else cached_input_cost_per_1m
    )
    written = min(cache_write_tokens(usage), counts.prompt - counts.cached)
    billable = counts.prompt - counts.cached - written
    return (
        (billable * input_cost_per_1m)
        + (written * input_cost_per_1m * cache_write_multiplier)
        + (counts.cached * cached_price)
        + (counts.completion * output_cost_per_1m)
    ) / 1_000_000


#: The codes a provider's content filter refuses with, exactly, lower case:
#: Qwen, Azure and OpenAI, Moonshot.
_REFUSAL_CODES = frozenset({
    "data_inspection_failed", "datainspectionfailed", "content_filter", "responsibleaipolicyviolation",
    "content_policy_violation",
})

#: What a filter's message says where its code says nothing: Qwen's native
#: answer, DeepSeek, Anthropic and Bedrock, Z.AI.
_REFUSAL_PHRASES = (
    "algo.datainspectionfailed", "data may contain inappropriate content", "content exists risk",
    "blocked by content filtering policy", "unsafe or sensitive content",
)

#: The finish reasons that say a filter kept the whole answer back.
_REFUSAL_FINISHES = frozenset({"content_filter", "refusal", "content_filtered", "guardrail_intervened"})


def _is_content_refusal(status_code: int, detail: Any, *, _depth: int = 0) -> bool:
    """True when a refused request was refused by the provider's content
    filter (Qwen answered a harmless Arabic question so, and the turn ended in
    an error: the real-use runs of 2026-11-22). Read from the error's own
    code, type and message, never from the whole body: a refused parameter
    named ``content_filter``, or a body that echoes the person's words, is no
    refusal of theirs."""
    if status_code not in (0, 400, 421, 451):
        return False
    body: Any = detail
    if isinstance(detail, str):
        try:
            body = json.loads(detail)
        except ValueError:
            body = {"message": detail}
    if not isinstance(body, dict):
        return False
    error = body.get("error") if isinstance(body.get("error"), dict) else body
    inner = error.get("innererror") if isinstance(error.get("innererror"), dict) else {}
    named = {str(part.get(key) or "").strip().lower() for part in (body, error, inner) for key in ("code", "type")}
    if named & _REFUSAL_CODES:
        return True
    said = error.get("message") or (body["error"] if isinstance(body.get("error"), str) else "")
    if any(phrase in str(said or "")[:300].lower() for phrase in _REFUSAL_PHRASES):
        return True
    # A router that passes the upstream's own error on (OpenRouter's
    # ``metadata.raw``: Qwen's data_inspection_failed behind it, the review of
    # d3ae5b2c8, N7) is read the same way, one level down.
    raw = error.get("metadata", {}).get("raw") if isinstance(error.get("metadata"), dict) else None
    return bool(_depth < 1 and raw and isinstance(raw, (str, dict))
                and _is_content_refusal(status_code, raw, _depth=_depth + 1))


def content_refusal(endpoint: str, status_code: int, detail: Any) -> LLMError | None:
    """The error of a message *endpoint*'s content filter refused (0: said in
    the stream), or None when it is another failure. Every client asks it
    before it reads a refused request any other way."""
    if not _is_content_refusal(status_code, detail):
        return None
    where = f" (HTTP {status_code})" if status_code else ""
    return LLMError(
        f"The content filter of {endpoint} refused the message{where}: {str(detail or '')[:200]}",
        transient=False, kind="content_refused",
    )


def refused_by_finish(endpoint: str, finish: str, content: str, tool_calls: Any) -> LLMError | None:
    """The same for an answer a filter kept back whole: a finish reason that
    says so, and nothing in the answer."""
    if str(finish or "").lower() not in _REFUSAL_FINISHES or str(content or "").strip() or tool_calls:
        return None
    return LLMError(
        f"The content filter of {endpoint} kept the answer back ({finish}).",
        transient=False, kind="content_refused",
    )


#: Waits after a 429 before the request is given up: each waits the
#: provider's Retry-After times 1.5 to the power of its place (FA-214: the
#: stream path had none, and one 429 ended the turn).
_RATE_LIMIT_RETRIES = 3


def _rate_limit_wait(headers: Any, retry: int) -> float:
    """How long to wait before retry number *retry* (0-based) after a 429."""
    return retry_after_seconds(headers) * (1.5 ** retry)


def retry_after_seconds(headers: Any, default: float = 30.0) -> float:
    """Parse a Retry-After header, clamped to [1.0, 60.0] seconds.

    A hostile or misbehaving server sending ``Retry-After: 3600`` used to
    stall a turn for hours — the sleep was honored unbounded and was
    invisible to httpx timeouts. The cap keeps backoff useful without
    surrendering the turn to an arbitrary header value.
    """
    retry_after = default
    if headers is not None:
        try:
            raw = headers.get("retry-after")
            if raw is None:
                raw = headers.get("Retry-After")
            if raw is not None and str(raw).strip():
                retry_after = float(raw)
        except (TypeError, ValueError, AttributeError):
            pass
    return min(max(1.0, float(retry_after)), 60.0)


# ── Configuration ─────────────────────────────────────────────────────


@dataclass
class LLMConfig:
    """Configuration for an LLM provider."""

    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    # No vendor default. `LLMConfig()` with nothing set used to mean
    # "gpt-4o-mini on api.openai.com", so any path that forgot to pass a
    # model silently became an OpenAI call -- and on an install with no
    # OpenAI key that surfaced as a 401 blamed on the provider layer rather
    # than as the missing setting it was. Empty is the honest value; the
    # caller that cannot supply one should say so.
    model: str = ""
    # 16384 default: 8192 truncates content-generation tasks (document
    # restructuring, research synthesis, long code) mid-stream, forcing
    # the wasteful auto-retry (doubles inference cost). 16384 is safe
    # across OpenAI (16k+), DeepSeek (16k+), Anthropic (8k+ with automatic
    # mapping), Qwen (32k+). Callers can override per-call for short tasks.
    max_tokens: int = 16384
    temperature: float = 0.7
    timeout: float = 60.0
    # Cost tracking (per 1M tokens, in USD). None: the price is not known,
    # and the call's cost is recorded as unknown (kazma_core.model_prices).
    # It was gpt-4o-mini's $0.15 / $0.60, applied to every model.
    input_cost_per_1m: float | None = None
    output_cost_per_1m: float | None = None
    # The price of input served from the provider's cache; None: a tenth of
    # the input price (``cost_from_usage``).
    cached_input_cost_per_1m: float | None = None
    # LiteLLM router support
    router: str | None = None
    fallback_model: str | None = None
    # Optional per-provider API version (Azure ``api-version``). Most
    # OpenAI-compatible providers ignore it; Azure passes it as a query
    # parameter on every request.
    api_version: str = ""
    # Headers sent on every request, from the provider row's
    # ``secret_headers`` (providers stage 2): a gateway's own sign-in, an
    # organisation id, OpenRouter's app name. Never logged.
    extra_headers: dict[str, str] = field(default_factory=dict)
    # Empty: ``Authorization: Bearer``, as every OpenAI-compatible provider.
    # A preset's declared scheme (``providers.apply_auth_headers``).
    auth_header: str = ""
    # ``(failed_key, exc) -> next key or None`` when the provider has more
    # than one key (providers stage 4, kazma_core.provider_keys). Blocking:
    # the client calls it off the loop.
    key_switch: Any = None

    def __post_init__(self) -> None:
        """Normalize base_url on construction — catches ALL code paths."""
        if self.base_url:
            self.base_url = normalize_provider_url(self.base_url)
        # httpx treats a timeout of 0 as "no timeout" — a config ``timeout: 0``
        # would silently disable every deadline on the client. Clamp
        # non-positive values back to the default.
        try:
            if float(self.timeout) <= 0:
                self.timeout = 60.0
        except (TypeError, ValueError):
            self.timeout = 60.0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> LLMConfig:
        """Create config from a dict (e.g. from kazma.yaml).

        Automatically normalizes base_url and model for local providers.
        """
        raw_url = d.get("base_url", cls.base_url)
        normalized_url = normalize_provider_url(raw_url)

        raw_model = d.get("model", cls.model)
        normalized_model = normalize_model_name(raw_model, normalized_url)

        raw_key = d.get("api_key", cls.api_key)
        resolved_key = get_dummy_api_key(normalized_url, raw_key)

        return cls(
            base_url=normalized_url,
            api_key=resolved_key,
            model=normalized_model,
            max_tokens=d.get("max_tokens", cls.max_tokens),
            temperature=d.get("temperature", cls.temperature),
            timeout=d.get("timeout", cls.timeout),
            input_cost_per_1m=d.get("input_cost_per_1m", cls.input_cost_per_1m),
            output_cost_per_1m=d.get("output_cost_per_1m", cls.output_cost_per_1m),
            cached_input_cost_per_1m=d.get("cached_input_cost_per_1m", cls.cached_input_cost_per_1m),
            router=d.get("router", cls.router),
            fallback_model=d.get("fallback_model", cls.fallback_model),
            api_version=str(d.get("api_version", cls.api_version) or ""),
            extra_headers=_header_dict(d.get("extra_headers")),
            key_switch=d.get("key_switch"),
            auth_header=str(d.get("auth_header", "") or ""),
        )


# ── Response types ────────────────────────────────────────────────────


@dataclass
class ToolCall:
    """A single tool call from the LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    """Parsed response from an LLM call."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""  # "stop", "tool_calls", "length"
    model: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    #: False when no price was known for the call (kazma_core.model_prices):
    #: ``cost_usd`` is then 0.0 and means "unknown", never "free".
    cost_known: bool = True
    duration_ms: float = 0.0
    #: Milliseconds from the first streamed chunk carrying output to the last
    #: (``llm_stream.GenerationClock``); None when the answer was not
    #: streamed or its window was too short to measure: such a call is in no
    #: rate (its ``duration_ms`` holds the time to the first token).
    generation_ms: float | None = None
    #: The output tokens produced inside that window (``GenerationClock.
    #: timing``: the first chunk's and unstreamed reasoning's are out); None
    #: with no measure. The reply's rate is the one over the other.
    generation_tokens: float | None = None
    #: Characters of hidden reasoning a thinking model returned beside the
    #: answer (DeepSeek's ``reasoning_content``). Not shown, not part of
    #: ``content``; it counts against ``max_tokens``.
    reasoning_chars: int = 0
    #: The thinking text itself, of a call whose answer was not streamed
    #: (the field, the reasoning parts, a think block taken out of the
    #: content). Never part of ``content``, never sent to a model; the web
    #: chat shows it when the owner asks (``agent/show_thinking.py``). A
    #: streamed call sends it as ``StreamDelta.thinking`` instead.
    thinking: str = ""
    #: True when the call that made this answer went out on the key of the
    #: person it was for (Spaces S2-04, ``LLMProvider._person_call``). The
    #: ledger records it from here (``llm_ledger.answered_with_own_key``):
    #: never from a provider's name, which may not be the client that
    #: answered (the review of S2-04).
    own_key: bool = False

    def output_detail(self) -> str:
        """What the completion's tokens went to, for a truncation warning."""
        details = self.usage.get("completion_tokens_details") if isinstance(self.usage, dict) else None
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
        return (f"completion_tokens={self.usage.get('completion_tokens') if isinstance(self.usage, dict) else None}, "
                f"reasoning_tokens={reasoning}, content_chars={len(self.content)}, "
                f"reasoning_chars={self.reasoning_chars}")


# ── Provider ──────────────────────────────────────────────────────────





_TOOL_COUNT_LIMIT_RES = (
    # Groq: "'tools' : maximum number of items is 128"
    re.compile(r"maximum number of items is (\d+)", re.I),
    # Defensive variants seen in the wild / documented by other gateways.
    re.compile(r"at most (\d+) tools?", re.I),
    re.compile(r"tools?[^.]{0,40}?maximum(?: of)? (\d+)", re.I),
)


def _parse_tool_count_limit(detail: str) -> int | None:
    """The tool-array cap a provider just named, or None.

    Only a COUNT limit counts. A malformed-schema rejection also mentions
    "tool" and must keep falling through to the strip-all path, because there
    is no number of tools that would make a broken schema valid.
    """
    text = str(detail or "")
    for pattern in _TOOL_COUNT_LIMIT_RES:
        m = pattern.search(text)
        if m:
            try:
                n = int(m.group(1))
            except (TypeError, ValueError):
                continue
            if n > 0:
                return n
    return None



def _otel_system_for(base_url: str | None) -> str:
    """`gen_ai.system` from the provider URL.

    The convention wants the provider ("openai", "anthropic", "deepseek"), not
    the gateway hostname. Unknown hosts fall back to "openai" because every one
    of them is reached over the OpenAI-compatible wire protocol, which is what
    the attribute is actually describing.
    """
    host = (base_url or "").lower()
    for needle, name in (
        ("anthropic", "anthropic"),
        ("deepseek", "deepseek"),
        ("groq", "groq"),
        ("openrouter", "openrouter"),
        ("generativelanguage", "gcp.gemini"),
        ("googleapis", "gcp.gemini"),
        ("bedrock", "aws.bedrock"),
        ("azure", "azure.ai.openai"),
        ("mistral", "mistral_ai"),
        ("cohere", "cohere"),
        ("x.ai", "xai"),
        ("localhost:11434", "ollama"),
        ("ollama", "ollama"),
        ("openai", "openai"),
    ):
        if needle in host:
            return name
    return "openai"


# One SSL context for the whole process, built off the event loop.
#
# `httpx.AsyncClient(...)` builds a default SSL context at construction, which
# loads the entire system CA store. On Windows that is slow enough to be
# visible: the operator's loop-stall watchdog caught a 16-second stall on
# 2026-09-12 whose stack was
#
#   ssl.py create_default_context
#   llm_provider._get_client
#   llm_provider.chat_stream
#   graph_supervisor.supervisor_node
#
# `_get_client` is `async`, so that CA load runs ON the event loop and blocks
# every other turn, heartbeat and websocket for its duration -- and it was paid
# again on every client rebuild (a provider switch, a key change, a reconfigure).
#
# Build it once, in a worker thread, and hand the same context to every client.
_SSL_CONTEXT: Any = None
_SSL_CONTEXT_LOCK = asyncio.Lock()


async def _shared_ssl_context() -> Any:
    """The process-wide SSL context, created off-loop on first use.

    Returns ``True`` (httpx's "verify normally" default) if a context cannot be
    built, so a failure here degrades to the old behaviour rather than
    disabling verification. Never returns ``False``.
    """
    global _SSL_CONTEXT
    if _SSL_CONTEXT is not None:
        return _SSL_CONTEXT
    async with _SSL_CONTEXT_LOCK:
        if _SSL_CONTEXT is not None:
            return _SSL_CONTEXT
        try:
            import ssl

            _SSL_CONTEXT = await asyncio.to_thread(ssl.create_default_context)
        except Exception:  # pragma: no cover - defensive
            logger.debug("[LLM] shared SSL context unavailable", exc_info=True)
            _SSL_CONTEXT = True
        return _SSL_CONTEXT


#: Signals that a 4xx means "this account is out of credit", not "slow down".
#:
#: Matching provider wording is normally a losing game, and this file says so
#: elsewhere. It is warranted here because the alternative is worse: an empty
#: balance retried as a blip wastes ~90s and then tells the operator to send
#: the message again, forever. These strings are drawn from the providers this
#: project actually ships support for; anything unmatched keeps the existing
#: retry behaviour, so a miss costs nothing beyond the status quo.
_BALANCE_EXHAUSTED_SIGNALS = (
    "insufficient balance",      # Z.AI (code 1113), DeepSeek
    "no resource package",       # Z.AI
    "please recharge",           # Z.AI / Qwen
    "insufficient_quota",        # OpenAI
    "exceeded your current quota",  # OpenAI
    "credit balance is too low",    # Anthropic
    "insufficient credits",      # OpenRouter
    "arrearage",                 # Qwen / DashScope
)


def _is_balance_exhausted(detail: str) -> bool:
    """True when a provider error body means 'no credit', not 'too fast'."""
    body = (detail or "").lower()
    return any(sig in body for sig in _BALANCE_EXHAUSTED_SIGNALS)


#: OpenRouter's app attribution (REMAINING 4.6): the two headers OpenRouter
#: reads to name the app a call came from on its public app rankings. They
#: name Kazma, never the person: the same two values from every install.
_ATTRIBUTION = {"HTTP-Referer": "https://kazma.ai", "X-Title": "Kazma"}
_ATTRIBUTION_HOSTS = ("openrouter.ai",)


def _attribution_headers(base_url: str) -> dict[str, str]:
    """The app attribution headers for a call to *base_url*: OpenRouter's
    own API only (the host or a subdomain of it), and not when
    ``KAZMA_OPENROUTER_ATTRIBUTION=0``."""
    if (os.environ.get("KAZMA_OPENROUTER_ATTRIBUTION") or "").strip().lower() in ("0", "false", "no", "off"):
        return {}
    try:
        host = (urllib.parse.urlsplit(base_url or "").hostname or "").lower()
    except ValueError:
        return {}
    if any(host == h or host.endswith("." + h) for h in _ATTRIBUTION_HOSTS):
        return dict(_ATTRIBUTION)
    return {}

#: The clients that carry a person's own key (Spaces S2-04), kept with the
#: client they stand in for: ``{client: {(account, key print): twin}}``.
#: Changed on the event loop only; a client that goes takes its twins.
_OWN_KEY_CLIENTS: weakref.WeakKeyDictionary[Any, dict[tuple[str, str], Any]] = weakref.WeakKeyDictionary()


def own_key_answer(response: Any) -> Any:
    """*response*, marked as made with the person's own key (Spaces S2-04):
    what a provider class's ``chat`` returns when it handed the call to the
    client carrying their key."""
    if response is not None:
        try:
            response.own_key = True
        except AttributeError:  # a stand-in answer that takes no attribute
            logger.debug("[LLMProvider] an answer of type %s cannot be marked", type(response).__name__)
    return response


def _delta_thinking(delta: Any) -> str:
    """The thinking text an OpenAI-compatible stream delta carries: its
    ``reasoning_content`` / ``reasoning`` field (DeepSeek, Qwen, OpenRouter)
    and the reasoning parts of a content list (Mistral). Never answer text."""
    if not isinstance(delta, dict):
        return ""
    field_text = delta.get("reasoning_content") or delta.get("reasoning") or ""
    return str(field_text) + thinking_of_parts(delta.get("content"))


def own_key_delta(delta: Any) -> Any:
    """A stream's *delta*, its final answer marked as made with the person's
    own key (Spaces S2-04)."""
    own_key_answer(getattr(delta, "response", None))
    return delta


class LLMProvider:
    """OpenAI-compatible LLM client using httpx.

    Works with:
    - OpenAI (api.openai.com)
    - LM Studio (localhost:1234)
    - Ollama (localhost:11434/v1)
    - LiteLLM (localhost:4000)
    - vLLM (localhost:8000/v1)
    - Any OpenAI-compatible API
    """

    #: This style sends a call's reasoning level where its endpoint has a
    #: switch Kazma knows (DeepSeek, Qwen, Google: ``_chat_payload``); a
    #: background call's level comes from its work (``call_bounds``, the
    #: recall fixes plan's B1b). A style with no switch says False, and the
    #: gate holds every style to what it says
    #: (``tests/test_background_call_bounds.py``).
    reasoning_switch: bool = True

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig()
        # Safety net: normalize base_url even if LLMConfig.__post_init__ was bypassed
        if self.config.base_url:
            self.config.base_url = normalize_provider_url(self.config.base_url)
        self._resolve_api_key()
        self._http: httpx.AsyncClient | None = None
        self._baked_auth: str | None = None
        # Strong references for fire-and-forget aclose() tasks scheduled by
        # reconfigure(), so CPython doesn't GC them before aclose runs. A set
        # (not a list) so add_done_callback(discard) works.
        self._pending_closes: set = set()
        # Direct (pre-gateway) egress — LiteLLM proxy is opt-in and live-read.
        self._direct_base_url = self.config.base_url
        self._direct_api_key = self.config.api_key
        self._via_gateway = False
        self._sync_gateway()
        logger.info(
            "LLMProvider initialized: base_url=%s model=%s",
            self.config.base_url,
            self.config.model,
        )

    def _sync_gateway(self) -> None:
        """Apply or remove the optional LiteLLM proxy (generic client only).

        Subclasses (Anthropic/Azure/Bedrock/Gemini) keep native endpoints
        (AGENTS.md §1). Live-read so ``KAZMA_LITELLM_URL`` / ConfigStore
        changes take effect on the next ``chat()``.
        """
        self._apply_egress(self._egress_target())

    async def _sync_gateway_async(self) -> None:
        """:meth:`_sync_gateway` for ``chat``: the read in a thread, the change
        of client on the loop (so no request in flight sees a half-changed one)."""
        self._apply_egress(await asyncio.to_thread(self._egress_target))

    def _egress_target(self) -> tuple[str, str, bool] | None:
        """Where the generic client's calls go now: the settings are read
        here, so async callers run this in a thread and apply the answer on
        the loop (audit 2026-10-26 AUD-111). None: nothing to apply."""
        if getattr(self, '_egress_frozen', False) or type(self) is not LLMProvider:
            return None
        # A Google Agent Platform key is not a Bearer token. The generic
        # egress proxy would send the call as one, and to its own address.
        from kazma_core.providers import GOOGLE_API_KEY_HEADER

        if str(getattr(self.config, "auth_header", "") or "") == GOOGLE_API_KEY_HEADER:
            return None
        from kazma_core.llm_gateway import resolve_generic_egress

        return resolve_generic_egress(self._direct_base_url, self._direct_api_key or "")

    def _apply_egress(self, target: tuple[str, str, bool] | None) -> None:
        """Apply :meth:`_egress_target`'s answer (reads nothing)."""
        if getattr(self, '_egress_frozen', False):
            return
        if type(self) is not LLMProvider:
            self._via_gateway = False
            return
        if target is None:
            return
        url, key, via = target
        self._via_gateway = via
        if url == self.config.base_url and key == (self.config.api_key or ""):
            return
        logger.info(
            "LLMProvider: generic egress %s → %s (gateway=%s)",
            self.config.base_url,
            url,
            via,
        )
        # Egress rewrite only: `url`/`key` here are derived FROM the direct
        # values, so writing them back would overwrite the operator's config
        # with the proxy's and make the next resolve a no-op.
        self.reconfigure(base_url=url, api_key=key, _egress_only=True)

    def _resolve_api_key(self) -> None:
        """Resolve API key from config or environment.

        The ``OPENAI_API_KEY`` / ``KAZMA_API_KEY`` env fallback applies ONLY
        to the generic OpenAI-compatible client. Native subclasses
        (Anthropic/Azure/Bedrock/Gemini) resolve their own vendor env keys in
        their constructors — inheriting an OpenAI key here would silently
        send it to the wrong vendor's endpoint as ``x-api-key`` / ``api-key``
        (opaque 401s; audit finding H-10).
        """
        from kazma_core.runtime.live_llm import coerce_api_key, url_is_local

        from kazma_core.providers import GOOGLE_API_KEY_HEADER

        key = coerce_api_key(self.config.api_key)
        is_generic = type(self) is LLMProvider
        # The Agent Platform key is not an OpenAI key. OPENAI_API_KEY and
        # KAZMA_API_KEY stay on the Bearer client (audit H-10).
        goog = str(getattr(self.config, "auth_header", "") or "") == GOOGLE_API_KEY_HEADER
        if not key and is_generic and not goog:
            key = coerce_api_key(os.getenv("OPENAI_API_KEY", ""))
        if not key and is_generic and not goog:
            key = coerce_api_key(os.getenv("KAZMA_API_KEY", ""))
        # Local servers need a non-empty header; cloud empty stays empty so
        # chat() can refuse instead of sending ``Bearer not-needed``.
        if not key and url_is_local(self.config.base_url or ""):
            key = "not-needed"
        self.config.api_key = key

    @staticmethod
    def _strip_non_ascii(value: str) -> str:
        """Remove non-ASCII characters from a value destined for an HTTP header.

        httpx raises ``UnicodeEncodeError`` (ascii codec) when a header value
        contains non-ASCII characters — e.g. an API key pasted with Arabic text
        by an Arabic-first operator. Strip them so the request can proceed
        instead of crashing with a cryptic "ascii codec can't encode" error.
        For local providers (Ollama/LM Studio) the key is ignored anyway; for
        cloud providers a stripped key fails auth with a clear 401 instead.
        """
        if not value:
            return value
        return "".join(ch for ch in value if ord(ch) < 128)

    # kazma-internal routing prefixes added by normalize_model_name()
    # (e.g. "ollama/llama3.2", "openai/local-model"). These identify the
    # provider inside kazma's registry/router but must NOT be sent to the
    # provider's API — Ollama/LM Studio expect the bare model name.
    # NOTE: only LOCAL providers (ollama, lm-studio, and localhost
    # OpenAI-compatible servers tagged "openai/") get a kazma-internal
    # routing prefix that must be stripped. Hosted providers (groq, openai,
    # anthropic, bedrock, azure) use model ids where the prefix is part of
    # the real upstream name (e.g. Groq's "groq/compound-mini") — stripping
    # it causes a 404 "model not found".
    _ROUTING_PREFIXES = ("ollama/", "lm-studio/")

    def _describe_endpoint(self) -> str:
        """Host the request actually went to, for error messages.

        The raw base_url can carry a path and (for some proxies) credentials,
        so report the host plus a short shape rather than echoing the URL.
        """
        url = getattr(self.config, "base_url", "") or ""
        if not url:
            return "<no base_url configured>"
        try:
            from urllib.parse import urlparse

            parsed = urlparse(url)
            return parsed.hostname or url
        except Exception:  # noqa: BLE001 — never fail while building an error
            return url

    @staticmethod
    def _strip_routing_prefix(model: str, base_url: str = "") -> str:
        """Strip kazma's internal provider routing prefix from a model name.

        ``normalize_model_name()`` tags local models with a provider prefix
        ("ollama/", "lm-studio/", "openai/") for routing, but the upstream
        local API (Ollama, LM Studio, …) expects the bare name
        ("qwen2.5:7b"). Sending "ollama/qwen2.5:7b" or "openai/qwen3" makes
        the local server reply 404 "model not found".

        The ``openai/`` prefix is stripped ONLY when the base URL points at
        a local OpenAI-compatible server that is not a LiteLLM proxy —
        LiteLLM (port 4000) routes BY that prefix ("openai/gpt-4o" is a
        real LiteLLM model id), so it must be preserved there.

        Hosted providers are NOT stripped: Groq's ``groq/compound-mini`` and
        similar ids include the prefix as part of the real upstream name.
        """
        if not model:
            return model
        for prefix in LLMProvider._ROUTING_PREFIXES:
            if model.startswith(prefix):
                return model[len(prefix):]
        if model.startswith("openai/") and LLMProvider._is_bare_local_server(base_url):
            return model[len("openai/"):]
        return LLMProvider._reconcile_vendor_prefix(model, base_url)

    @staticmethod
    def _reconcile_vendor_prefix(model: str, base_url: str = "") -> str:
        """Drop a vendor prefix the target provider does not actually use.

        The same model is spelled differently depending on how you reach it:

            OpenRouter    z-ai/glm-5.3-flash
            Z.AI direct   glm-5.3-flash

        Pick the aggregator spelling while pointed at the vendor's own API and
        the request goes out verbatim, because any name containing "/" is
        passed through untouched. Z.AI answers
        ``{"code":"1211","message":"Unknown Model, please check the model
        code."}`` and nothing in the product explains why (live report,
        2026-09-16, Telegram).

        Blanket prefix-stripping is NOT the fix and would cause the mirror-image
        bug: ``groq/compound-mini`` is Groq's REAL upstream id, so stripping it
        at api.groq.com breaks a working setup. The comment on
        ``_strip_routing_prefix`` says exactly this.

        So decide from the provider's OWN discovered model list rather than
        from a hardcoded vendor table: strip only when the bare name is known
        to this provider and the prefixed one is not. Groq keeps its prefix
        (``groq/compound-mini`` IS in its list); Z.AI loses the foreign one
        (``glm-5.3-flash`` is in its list, ``z-ai/glm-5.3-flash`` is not).
        Unknown either way -> unchanged, because a guess here is what caused
        the problem.
        """
        if "/" not in model or not base_url:
            return model
        bare = model.split("/", 1)[1]
        if not bare:
            return model
        try:
            known = LLMProvider._known_models_for(base_url)
        except Exception:  # noqa: BLE001 — never fail a call over a lookup
            return model
        if not known:
            return model
        if model in known:
            return model          # the prefixed id is the real one (Groq)
        if bare in known:
            logger.info(
                "[llm] model %r is not offered by %s but %r is — sending the "
                "bare id. The prefixed spelling belongs to an aggregator "
                "(e.g. OpenRouter); the direct API uses the bare one.",
                model, LLMProvider._host_of(base_url), bare,
            )
            return bare
        return model

    @staticmethod
    def _host_of(base_url: str) -> str:
        try:
            from urllib.parse import urlparse

            return urlparse(base_url).hostname or base_url
        except Exception:  # noqa: BLE001
            return base_url

    @staticmethod
    def _known_models_for(base_url: str) -> set[str]:
        """Models discovered for whichever configured provider owns *base_url*."""
        import json as _json

        from kazma_core.config_store import get_config_store
        from kazma_core.model_registry_store import load_providers

        cs = get_config_store()
        host = LLMProvider._host_of(base_url)
        names = [
            str(p.get("name"))
            for p in load_providers(cs)
            if isinstance(p, dict)
            and LLMProvider._host_of(str(p.get("base_url") or "")) == host
        ]
        if not names:
            return set()
        discovered = cs.get("registry.discovered_models")
        if isinstance(discovered, str):
            discovered = _json.loads(discovered or "{}")
        out: set[str] = set()
        for name in names:
            out.update(str(m) for m in (discovered or {}).get(name, []) or [])
        return out

    @staticmethod
    def _is_bare_local_server(base_url: str) -> bool:
        """True when ``base_url`` is a local server expecting bare model ids.

        Mirrors the ``normalize_model_name()`` tagging rules (localhost /
        LM Studio, port 1234) minus the LiteLLM proxy (port 4000), whose
        "openai/<model>" ids are meaningful upstream route names.
        """
        if not base_url:
            return False
        try:
            from urllib.parse import urlparse as _up

            parsed = _up(base_url)
            host = (parsed.hostname or "").lower()
            port = parsed.port
        except ValueError:
            return False
        if port == 4000 or "litellm" in host:
            return False
        return host in ("localhost", "127.0.0.1", "0.0.0.0") or "lm-studio" in host or "lmstudio" in host

    def _require_usable_key(self) -> str:
        """Return the key to send, or raise a permanent auth error.

        Cloud URLs must not leave this process with ``Bearer not-needed`` /
        ``Bearer None`` / a vault pointer. Local servers still accept a dummy.
        """
        from kazma_core.runtime.live_llm import coerce_api_key, key_is_usable, url_is_cloud

        key = coerce_api_key(self.config.api_key)
        url = self.config.base_url or ""
        if url_is_cloud(url) and not key_is_usable(key):
            raise LLMError(
                f"LLM call failed (HTTP 401): no usable API key for {url}",
                transient=False,
                kind="auth",
            )
        return key

    def _auth_marker(self, key: str) -> str:
        """The auth value baked into the HTTP client, from the one header function."""
        from kazma_core.providers import GOOGLE_API_KEY_HEADER, apply_auth_headers

        scheme = str(getattr(self.config, "auth_header", "") or "") or "Bearer"
        sent = apply_auth_headers({}, scheme, key)
        if scheme == GOOGLE_API_KEY_HEADER:
            return sent.get(GOOGLE_API_KEY_HEADER, "")
        return sent.get("Authorization", "")

    async def _get_client(self) -> httpx.AsyncClient:
        """Lazy-init the HTTP client."""
        self._require_usable_key()
        if self._http is None or self._http.is_closed:
            # Reuse the single normalization SoT (url_utils) instead of a
            # second, independent /v1-append here — the inline copy exempted
            # only ports 11434/4000 and re-mutated already-normalized custom
            # gateway URLs (e.g. https://gw.example.com/api → /api/v1).
            base = normalize_provider_url(self.config.base_url)
            if base != self.config.base_url:
                logger.warning(
                    "LLMProvider: /v1 was missing — forced to %s", base
                )
                self.config.base_url = base
            base = base.rstrip("/")

            logger.debug("Creating httpx client: base_url=%s", base)
            api_key = self._require_usable_key()
            safe_key = LLMProvider._strip_non_ascii(api_key)
            if safe_key != api_key:
                logger.warning(
                    "LLMProvider: API key contained non-ASCII characters; these "
                    "were stripped. If you use a cloud provider, set a valid ASCII "
                    "API key in Settings > Providers & Connectors."
                )
            from kazma_core.providers import add_row_headers, apply_auth_headers

            scheme = str(getattr(self.config, "auth_header", "") or "") or "Bearer"
            # The key first (the one place a key is attached), then the row's
            # own headers, which win in any case spelling: a gateway that signs
            # in with its own Authorization header gets it (providers stage 2).
            # Google's API-key header alone never sends Authorization.
            headers = {"Content-Type": "application/json", **_attribution_headers(base)}
            apply_auth_headers(headers, scheme, safe_key)
            add_row_headers(headers, self.config.extra_headers, scheme)
            from kazma_core.call_bounds import bound_request

            self._http = httpx.AsyncClient(
                base_url=base,
                headers=headers,
                timeout=httpx.Timeout(self.config.timeout, connect=10.0),
                verify=await _shared_ssl_context(),
                # A background call's own bound on each request it sends
                # (call_bounds, the recall fixes plan's B1).
                event_hooks={"request": [bound_request]},
            )
            self._baked_auth = self._auth_marker(safe_key)
        else:
            # Key changed on this instance without reconfigure() — rebuild.
            expected = self._auth_marker(LLMProvider._strip_non_ascii(self._require_usable_key()))
            baked = getattr(self, "_baked_auth", None)
            if baked is not None and baked != expected:
                old = self._http
                self._http = None
                self._baked_auth = None
                if old is not None:
                    try:
                        import asyncio

                        try:
                            loop = asyncio.get_running_loop()
                            task = loop.create_task(old.aclose())
                            self._pending_closes.add(task)
                            task.add_done_callback(self._pending_closes.discard)
                        except RuntimeError:
                            pass
                    except Exception:
                        pass
                return await self._get_client()
        return self._http

    async def get_client(self) -> httpx.AsyncClient:
        """Public accessor for the HTTP client (lazy-init).

        This is the public alias for ``_get_client()`` so UI code does
        not need to access a private method.
        """
        return await self._get_client()

    async def _refuse_a_model_not_allowed(self, model: str | None) -> None:
        """Spaces S2-03: a model the person this work is for may not use is
        never called (``spaces.person_models.call_refusal``). Every ``chat``
        and ``chat_stream`` of every provider class asks it first. Only where
        Spaces is enforced and a person is bound (in memory: an install with
        one account stops here); the identity store is read off the loop."""
        from kazma_core.spaces.scope import bound_asker, spaces_enforced

        if not spaces_enforced() or not bound_asker():
            return
        from kazma_core.spaces.person_models import call_refusal

        why = await asyncio.to_thread(
            call_refusal, str(getattr(self, "provider_name", "") or ""), str(model or self.config.model or ""),
        )
        if why:
            raise LLMError(f"Not sent: {why}", kind="model_not_allowed", transient=False)

    async def _person_call(self, model: str | None) -> LLMProvider | None:
        """What every ``chat`` and ``chat_stream`` of every provider class
        asks first, for the person the work is for (Spaces S2-03, S2-04):
        a model they may not use is refused
        (:meth:`_refuse_a_model_not_allowed`), and when they have a key of
        their own for this provider the client that carries it is returned
        (``spaces.own_keys``): the caller hands the whole call to it, so it
        is made with their key alone. None: this client makes the call.
        Only where Spaces is enforced and a person is bound (in memory: an
        install with one account reads nothing); the stores off the loop."""
        await self._refuse_a_model_not_allowed(model)
        self._refuse_the_owners_environment_elsewhere()
        if getattr(self, "_carries_own_key", "") or getattr(self, "_key_is_given", False):
            # Already the person's own client, or a client built with a key
            # someone typed (a check of a key before it is kept).
            return None
        from kazma_core.spaces.scope import bound_asker, spaces_enforced

        if not spaces_enforced() or not bound_asker():
            return None
        from kazma_core.spaces.own_keys import OwnKeyUnreadable, key_for_call

        try:
            found = await asyncio.to_thread(key_for_call, str(getattr(self, "provider_name", "") or ""))
        except OwnKeyUnreadable as exc:
            raise LLMError(f"Not sent: {exc}", kind="own_key_unreadable", transient=True) from exc
        if found is None:
            from kazma_core.spaces.daily_limits import own_keys_only

            if own_keys_only():
                # A turn let in past the person's daily limit on their own
                # key: the install's key is never used for it.
                raise LLMError(
                    f"Not sent: the person this turn is for reached their daily limit, and "
                    f"{getattr(self, 'provider_name', '') or 'this provider'} is not one they hold a key for",
                    kind="daily_limit", transient=False,
                )
            return None
        account, key, entry = found
        return await self._own_key_client(account, key, entry)

    def _refuse_the_owners_environment_elsewhere(self) -> None:
        """Refuse a call outside the owner's space on a client built with the
        owner's environment (Google Agent Platform's ``VERTEX_*``,
        ``provider_adapters.build_client``): a cache that is not kept per
        space (the registry's, a failover chain's) may hand it to another
        space's work, whose call must not carry the owner's key or bill the
        owner's project. A ContextVar read: no I/O.
        """
        if not getattr(self, "_owner_environment", ""):
            return
        from kazma_core.spaces.connected_accounts import connected_space
        from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound

        try:
            owner = connected_space() == OWNER_SPACE_ID
        except NoSpaceBound:
            owner = False
        if not owner:
            raise LLMError(
                f"Not sent: {getattr(self, 'provider_name', '') or 'this provider'} is signed in with "
                "the owner's environment, which only the owner's space uses",
                kind="owner_environment", transient=False,
            )

    async def _own_key_client(self, account: str, key: str, entry: dict[str, Any]) -> LLMProvider:
        """This client's twin for *account*'s own *key* (Spaces S2-04), kept
        with this client once per person and key; a twin of an earlier key
        of theirs is closed. Built off the loop (a client's construction
        reads its egress settings); the cache is changed on the loop."""
        import hashlib

        print_ = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        held = _OWN_KEY_CLIENTS.setdefault(self, {})
        twin = held.get((account, print_))
        if twin is not None:
            return twin
        built = await asyncio.to_thread(self._build_own_key_client, account, key, entry)
        twin = held.get((account, print_))
        if twin is not None:  # another call built it meanwhile
            await built.close()
            return twin
        for old in [k for k in held if k[0] == account]:
            await held.pop(old).close()
        held[(account, print_)] = built
        return built

    def _build_own_key_client(self, account: str, key: str, entry: dict[str, Any]) -> LLMProvider:
        """The twin: this client's provider row, model and prices, with
        *key*; none of the row's secret headers (the install's own sign-in
        to a gateway or an organisation, never sent with their key); no
        switch to the install's other keys (providers stage 4); never
        through the install's egress proxy, whose own key would stand in for
        theirs. Blocking."""
        from dataclasses import replace

        from kazma_core.provider_adapters import build_client

        # The provider's own address, kept as a string of its own: the
        # constructor may route the config it is given through the install's
        # egress proxy IN PLACE (``_sync_gateway``), and a comparison with
        # that same object then saw no change (the review of S2-04: her key
        # went to the install's LiteLLM proxy).
        direct = str(getattr(self, "_direct_base_url", "") or self.config.base_url or "")
        config = replace(self.config, api_key=key, key_switch=None, base_url=direct, extra_headers={})
        twin = build_client(str(getattr(self, "provider_name", "") or ""), config, entry)
        twin._egress_frozen = True
        twin._via_gateway = False
        if str(twin.config.base_url or "") != direct or str(twin.config.api_key or "") != key:
            # Its constructor routed it through the egress proxy: back to the
            # provider's own address, with her key.
            twin.reconfigure(base_url=direct, api_key=key)
        twin._carries_own_key = account
        return twin

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning: str | None = None,
    ) -> LLMResponse:
        """Send a chat completion request, wrapped in a GenAI span.

        The span is the OpenTelemetry GenAI convention (R-3): an enterprise
        already running OTel sees Kazma's LLM calls in the dashboards it has.
        It is a no-op when `opentelemetry` is not installed, which is the
        default, and it records metadata only -- never prompts or completions.

        It wraps the whole call rather than each attempt, because a caller who
        waited 40 seconds across three retries waited 40 seconds; per-attempt
        spans would report three fast calls and hide the latency that was
        actually experienced.
        """
        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            return own_key_answer(await LLMProvider.chat(
                own, messages, tools, max_tokens, temperature, model, response_format, reasoning,
            ))
        from kazma_core.observability.genai_otel import (
            genai_chat_span,
            record_chat_response,
        )

        with genai_chat_span(
            system=_otel_system_for(self.config.base_url),
            model=str(model or self.config.model or "unknown"),
            max_tokens=max_tokens if max_tokens is not None else self.config.max_tokens,
            temperature=temperature if temperature is not None else self.config.temperature,
        ) as _span:
            response = await self._with_key_switches(
                self._chat_inner,
                messages,
                tools=tools,
                max_tokens=max_tokens,
                temperature=temperature,
                model=model,
                response_format=response_format,
                reasoning=reasoning,
            )
            record_chat_response(_span, response)
            return response

    async def _switch_key_after(self, exc: BaseException) -> bool:
        """True when the call failed for its KEY and the provider gave
        another (providers stage 4): the client now holds it. A person's own
        key (Spaces S2-04) gives way to nothing: its failure is said as
        theirs, and the install's keys are never tried in its place."""
        if getattr(self, "_carries_own_key", ""):
            from kazma_core.provider_keys import key_failure

            why = key_failure(exc)[0]
            if why:
                said = {"refused": "was refused", "no_credit": "has no credit left",
                        "rate_limited": "is being limited by the provider"}.get(why, "failed")
                raise LLMError(
                    f"Your own key for {getattr(self, 'provider_name', '') or 'this provider'} {said} "
                    f"({exc}). Change it in Settings, My account, or remove it to use the install's key.",
                    kind=str(getattr(exc, "kind", "") or ""), transient=bool(getattr(exc, "transient", False)),
                ) from exc
            return False
        switch = getattr(self.config, "key_switch", None)
        if not callable(switch):
            return False
        from kazma_core.provider_keys import key_failure

        if not key_failure(exc)[0]:
            return False
        failed = str(self.config.api_key or "")
        from kazma_core.db.pg_helpers import store_errors

        try:
            new_key = await asyncio.to_thread(switch, failed, exc)
        except store_errors():  # no switch: the call's own failure stands
            logger.warning("[LLMProvider] could not switch keys", exc_info=True)
            return False
        if not new_key or new_key == failed:
            return False
        self.reconfigure(api_key=new_key)
        return True

    async def _with_key_switches(self, call: Any, *args: Any, **kwargs: Any) -> Any:
        """*call*, again with the provider's next key each time it fails for
        its key, at most ``provider_keys.MAX_SWITCHES`` times."""
        from kazma_core.provider_keys import MAX_SWITCHES

        for _ in range(MAX_SWITCHES):
            try:
                return await call(*args, **kwargs)
            except LLMError as exc:
                if not await self._switch_key_after(exc):
                    raise
        return await call(*args, **kwargs)

    async def _chat_inner(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning: str | None = None,
    ) -> LLMResponse:
        """Send a chat completion request.

        Args:
            messages: Conversation messages in OpenAI format.
            tools: Optional tool definitions in OpenAI function-calling format.
            max_tokens: Override max_tokens for this call.
            temperature: Override temperature for this call.
            model: Override model for this call (e.g. from ModelRouter).
            response_format: Optional OpenAI structured-output body
                (``{"type": "json_schema", "json_schema": {...}}`` or
                ``{"type": "json_object"}``). Never attached by the
                supervisor loop — callers opt in per request. Unsupported
                providers are retried once without it.
            reasoning: ``"off"`` asks a thinking model for the answer alone,
                where the endpoint has a switch (see
                :meth:`can_turn_off_reasoning`); ignored elsewhere.

        Returns:
            LLMResponse with content, tool_calls, usage, and cost.
        """
        # The egress and the provider's known models are settings reads: off
        # the loop on every model call (audit 2026-10-26 AUD-111).
        await self._sync_gateway_async()
        client = await self._get_client()

        payload = await asyncio.to_thread(
            self._chat_payload,
            messages, tools, max_tokens, temperature, model, response_format, reasoning
        )

        start = time.monotonic()

        try:
            resp = await client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = self._json_answer(resp)
        except httpx.HTTPStatusError as e:
            # Capture the response body so the user can see WHY the API
            # rejected the request (e.g. invalid model, bad tool schema).
            detail = ""
            try:
                detail = e.response.text
            except Exception as _e:
                logger.debug("Failed to read error response body: %s", _e)
                detail = ""
            status_code = e.response.status_code if e.response is not None else 0

            logger.error(
                "LLM call failed: %s | status=%s | response_body=%s | model=%s | tools=%d",
                e,
                status_code,
                detail[:500],
                payload.get("model"),
                len(tools) if tools else 0,
            )

            # ── Exhausted balance masquerading as a rate limit ─────────────
            #
            # Several providers return 429 for "you have no credit left".
            # Z.AI, live 2026-09-16:
            #   429 {"error":{"code":"1113","message":"Insufficient balance or
            #        no resource package. Please recharge."}}
            #
            # Retrying that is pointless and the advice it produces is wrong:
            # the 429 path burned ~90s on three backoffs and then told the
            # operator "transient network/rate-limit blips usually clear on
            # the next turn — please send your message again", which will fail
            # identically forever. A quota that is empty is a PERMANENT
            # condition with a specific human fix (top up / change provider),
            # and saying otherwise sends someone to retry instead of to the
            # billing page.
            if status_code == 429 and _is_balance_exhausted(detail):
                raise LLMError(
                    f"The {self._describe_endpoint()} account has no credit left "
                    f"(model {payload.get('model') or '<unset>'!r}). This will not "
                    f"clear by retrying — top up that provider, or switch to "
                    f"another in Settings → Providers. Provider said: "
                    f"{detail[:200]}",
                    transient=False,
                ) from e

            # ── Rate-limit handling (429 Too Many Requests) ────────────────
            if status_code == 429:
                retry_after = retry_after_seconds(
                    e.response.headers if e.response is not None else None
                )
                logger.warning(
                    "Rate limited (429) — retrying after %.1fs with exponential backoff",
                    retry_after,
                )

                # Exponential backoff (max 3 retries)
                _waited = 0.0
                for retry_attempt in range(_RATE_LIMIT_RETRIES):
                    _wait = retry_after * (1.5 ** retry_attempt)
                    await asyncio.sleep(_wait)
                    _waited += _wait
                    try:
                        resp = await client.post("/chat/completions", json=payload)
                        if resp.status_code != 429:
                            resp.raise_for_status()
                            data = self._json_answer(resp)
                            # Return the successful response after retry
                            duration_ms = (time.monotonic() - start) * 1000
                            response = self._parse_response(data, duration_ms)
                            return response
                        # Still 429, continue retrying
                    except httpx.HTTPStatusError as retry_err:
                        if retry_err.response is not None and retry_err.response.status_code != 429:
                            # Non-429 during 429 backoff (e.g. a 5xx). A bare
                            # `raise` escapes chat() as a raw
                            # httpx.HTTPStatusError — unclassified, so the
                            # supervisor treats it as permanent and model
                            # failover refuses to fire. Classify here: 5xx is
                            # transient per the §3 taxonomy; 4xx is permanent.
                            _retry_sc = retry_err.response.status_code
                            _retry_detail = ""
                            try:
                                _retry_detail = retry_err.response.text
                            except Exception:
                                _retry_detail = ""
                            raise LLMError(
                                f"LLM call failed during 429 backoff (HTTP {_retry_sc}): "
                                f"{_retry_detail[:300]}",
                                transient=(_retry_sc >= 500),
                            ) from retry_err
                        # Still rate-limited, continue retrying
                        continue
                else:
                    # All retries exhausted with 429. Per AGENTS.md §3 a 429 IS
                    # transient (so model failover still fires), but we tag it
                    # kind="rate_limit_exhausted" so the supervisor's own
                    # retry loop skips re-invoking THIS provider (we already
                    # did bounded exponential backoff here) — re-retrying would
                    # amplify load against an already-rate-limited provider.
                    raise LLMError(
                        f"LLM rate-limited: {_RATE_LIMIT_RETRIES + 1} attempts over "
                        f"{_waited:.0f}s: {detail[:300]}",
                        transient=True,
                        kind="rate_limit_exhausted",
                        attempts=_RATE_LIMIT_RETRIES + 1,
                        waited_s=_waited,
                    ) from e

            # ── Context-window overflow ─────────────────────────────────
            # Providers reject over-long prompts with 400 (OpenAI
            # "context_length_exceeded", Anthropic "invalid_request_error:
            # prompt is too long", DeepSeek "context length", etc.). This is
            # NOT a tool-schema problem and NOT transient — the only correct
            # recovery is compact-and-retry. Tag it with kind so the
            # supervisor/watchdog can route it to compaction instead of
            # failing the turn or stripping tools.
            detail_lower = detail.lower()
            # A bare 413 needs no marker. "Payload Too Large" is what the status
            # code *means*, and on a chat-completions endpoint the payload is
            # the prompt. Groq says `{"code":"request_too_large","message":
            # "Request Entity Too Large"}`, which matches none of the markers
            # below, so it fell through to a generic failure and the operator
            # got "the model rejected the request" instead of a compaction
            # (2026-09-12). Matching provider wording is a losing game; the
            # status code is the contract.
            if status_code == 413 or (
                status_code in (400, 422)
                and any(
                    marker in detail_lower
                    for marker in (
                        "context_length_exceeded",
                        "maximum context length",
                        "context window",
                        "prompt is too long",
                        "too many tokens",
                        "input is too long",
                        "exceeds the context",
                        "context length",
                        "request too large",
                        "request_too_large",
                        "request entity too large",
                    )
                )
            ):
                logger.warning(
                    "Provider rejected request for context overflow (HTTP %s): %s",
                    status_code,
                    detail[:200],
                )
                raise LLMError(
                    f"Prompt exceeds the model context window (HTTP {status_code}): "
                    f"{detail[:300]}",
                    transient=False,
                    kind="context_overflow",
                ) from e

            # ── The provider's content filter ───────────────────────────
            # Permanent here -- it would refuse it again -- and answered by
            # another vendor's backup where there is one (agent/content_refusal.py).
            # Before the tool branches: a refusal that mentions a "function"
            # was retried with no tools.
            refused = content_refusal(self._describe_endpoint(), status_code, detail)
            if refused is not None:
                raise refused from e

            # ── A refused request field (providers stage 1) ─────────────
            # o-series / GPT-5 models (and an endpoint serving them) refuse
            # ``max_tokens`` and any temperature but the default. Ask again
            # without what was refused -- at most once per field -- and
            # remember it for this endpoint and model.
            fixed_answer = await self._retry_refused_parameters(client, payload, status_code, detail, start)
            if fixed_answer is not None:
                return fixed_answer

            # ── Tool-definition fallback ────────────────────────────────
            # NVIDIA NIM / some providers reject tool-calling with a
            # 404 "Function not found for account" for models that don't
            # support function calling. OpenAI-compatible providers may
            # also reject malformed tool schemas with 400/422. Retry
            # without tools so the user still gets a text response.
            # NOTE: the 404 "function not found" branch must stay (AGENTS.md).
            nim_function_not_found = (
                status_code == 404 and "function" in detail_lower
            )
            # 400/422 with tool/function validation language indicates a
            # tool-definition problem rather than a request-shape problem.
            tool_schema_error = (
                status_code in (400, 422)
                and any(tok in detail_lower for tok in ("tool", "function"))
            )
            # A COUNT limit is not a schema problem, and must not be treated
            # as one. Groq caps the tool array at 128; Kazma sends the whole
            # registry (174 on the operator's box on 2026-09-11), so every call
            # 400'd with:
            #
            #   {"error":{"message":"'tools' : maximum number of items is 128"}}
            #
            # That message contains "tool", so it fell into the branch below and
            # the turn was retried with NO tools at all -- the model answered,
            # politely and uselessly, having lost every capability it had. A
            # silent downgrade from "agent" to "chatbot" is worse than an error,
            # because nothing in the reply says it happened.
            #
            # Retry trimmed to the limit the provider just named instead. The
            # first N is arbitrary, but N tools beat zero tools by a wide margin.
            tool_cap = _parse_tool_count_limit(detail) if tools else None
            if tool_cap is not None and len(tools) > tool_cap:
                logger.warning(
                    "Provider caps tools at %d and %d were sent (HTTP %s) — "
                    "retrying with the first %d instead of dropping all of "
                    "them. Narrow the tool surface for this provider to choose "
                    "which ones survive.",
                    tool_cap, len(tools), status_code, tool_cap,
                )
                payload["tools"] = list(tools)[:tool_cap]
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                    duration_ms = (time.monotonic() - start) * 1000
                    return self._parse_response(data, duration_ms)
                except httpx.HTTPStatusError:
                    logger.warning(
                        "Trimmed retry also rejected — falling back to no tools."
                    )

            if tools and (nim_function_not_found or tool_schema_error):
                logger.warning(
                    "Provider rejected tool definitions (HTTP %s) — retrying "
                    "without tools (model may not support tool use).",
                    status_code,
                )
                payload.pop("tools", None)
                payload.pop("tool_choice", None)
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                except httpx.HTTPStatusError as retry_err:
                    retry_detail = ""
                    try:
                        retry_detail = retry_err.response.text
                    except Exception as _e:
                        logger.debug("Failed to read retry error body: %s", _e)
                        retry_detail = ""
                    raise LLMError(
                        f"LLM call failed (HTTP {retry_err.response.status_code}): {retry_detail[:300]}",
                        transient=_http_status_is_transient(retry_err.response.status_code),
                    ) from retry_err
                duration_ms = (time.monotonic() - start) * 1000
                response = self._parse_response(data, duration_ms)
                return response

            # ── Structured-output fallback ──────────────────────────────
            # Local servers and older OpenAI-compat endpoints 400 on
            # response_format / json_schema. Retry once without it so a
            # caller that opted in still gets a text reply.
            rf_unsupported = (
                bool(response_format)
                and status_code in (400, 422)
                and any(
                    tok in detail_lower
                    for tok in ("response_format", "json_schema", "json_object")
                )
            )
            if rf_unsupported and "response_format" in payload:
                logger.warning(
                    "Provider rejected response_format (HTTP %s) — retrying without it.",
                    status_code,
                )
                payload.pop("response_format", None)
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                except httpx.HTTPStatusError as retry_err:
                    retry_detail = ""
                    try:
                        retry_detail = retry_err.response.text
                    except Exception as _e:
                        logger.debug("Failed to read retry error body: %s", _e)
                        retry_detail = ""
                    raise LLMError(
                        f"LLM call failed (HTTP {retry_err.response.status_code}): {retry_detail[:300]}",
                        transient=_http_status_is_transient(retry_err.response.status_code),
                    ) from retry_err
                duration_ms = (time.monotonic() - start) * 1000
                response = self._parse_response(data, duration_ms)
                return response

            # ── Reasoning switch fallback ───────────────────────────────
            # A DeepSeek model without the thinking switch, or without an
            # effort level, may refuse the field, and so may a Qwen model
            # that only thinks, or only streams with it set: answer as
            # before, with the model's own default.
            if (any(field in payload for field in _REASONING_FIELDS)
                    and status_code in (400, 422)
                    and ("thinking" in detail_lower or "reasoning" in detail_lower)):
                logger.warning(
                    "Provider rejected the reasoning switch (HTTP %s) — retrying without it.",
                    status_code,
                )
                for field in _REASONING_FIELDS:
                    payload.pop(field, None)
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                except httpx.HTTPStatusError as retry_err:
                    raise LLMError(
                        f"LLM call failed (HTTP {retry_err.response.status_code})",
                        transient=_http_status_is_transient(retry_err.response.status_code),
                    ) from retry_err
                return self._parse_response(data, (time.monotonic() - start) * 1000)

            # Try fallback model if configured
            if self.config.fallback_model:
                logger.info("Retrying with fallback model: %s", self.config.fallback_model)
                payload["model"] = self.config.fallback_model
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                except Exception as fallback_error:
                    logger.error("Fallback model also failed: %s", fallback_error)
                    # Classify like the primary path: a transient outage on
                    # either side (network / 5xx / 429) must stay retryable —
                    # defaulting to permanent froze failover chains (audit).
                    _fb_resp = getattr(fallback_error, "response", None)
                    _fb_code = getattr(_fb_resp, "status_code", None)
                    _combo_transient = (
                        status_code >= 500
                        or status_code == 429
                        or _fb_code is None      # network-level failure (no response)
                        or _fb_code >= 500
                        or _fb_code == 429
                    )
                    raise LLMError(
                        f"Primary and fallback models failed: {e} / {fallback_error}",
                        transient=_combo_transient,
                    ) from e
            else:
                # Name the model AND the endpoint. The 401 branch above has
                # always said "rejected by {model} / {base_url}"; this branch
                # printed only the vendor's raw body, so a model/provider
                # mismatch surfaced as e.g. Z.AI's
                #   {"error":{"code":"1211","message":"Unknown Model, ..."}}
                # with nothing saying WHICH model was sent WHERE — the single
                # most useful fact, and the one the operator cannot get any
                # other way (audit 2026-09-16).
                #
                # Classified by the status like every other branch: a 5xx
                # here was raised permanent, so a provider 503 inside
                # resilient_chat failed fast with no retry and no failover
                # (audit 2026-10-26 AUD-014, §3).
                raise LLMError(
                    f"LLM call failed (HTTP {status_code}) for model "
                    f"{payload.get('model') or '<unset>'!r} at "
                    f"{self._describe_endpoint()}: {detail[:300]}",
                    transient=_http_status_is_transient(status_code),
                ) from e
        except LLMError:
            # Already a structured LLM error — re-raise without wrapping
            # to avoid nested "LLM call failed: LLM call failed: ..." messages.
            raise
        except (httpx.ConnectError, httpx.TimeoutException) as e:
            recovered = await self._retry_direct_after_gateway_fail(payload, e)
            if recovered is not None:
                return recovered
            logger.error("LLM call failed (network): %s", e)
            raise LLMError(
                f"LLM call failed (network): {e}", transient=True
            ) from e
        except httpx.ReadError as e:
            # Mid-stream response drop (connection reset while reading the
            # response body). Transient — retrying may succeed.
            logger.error("LLM call failed (network read): %s", e)
            raise LLMError(
                f"LLM call failed (network): {e}", transient=True
            ) from e
        except httpx.RemoteProtocolError as e:
            # Server closed the connection unexpectedly. Transient.
            logger.error("LLM call failed (network): %s", e)
            raise LLMError(
                f"LLM call failed (network): {e}", transient=True
            ) from e
        except UnicodeEncodeError as e:
            # Non-ASCII in a header value (e.g. API key) — httpx fails to
            # encode the request. Surface a clear, actionable message.
            logger.error("LLM request encoding failed (non-ASCII config?): %s", e)
            raise LLMError(
                "The model request could not be encoded. Check that your API key "
                "and model name contain only standard (ASCII) characters — "
                "remove any Arabic or other non-English text from Settings.",
                transient=False,
            ) from e
        except RuntimeError as e:
            if "Event loop is closed" in str(e):
                logger.warning("LLMProvider: Event loop was closed. Re-creating HTTP client and retrying request.")
                self._http = None
                client = await self._get_client()
                # This retry lives inside the except handler, so it is NOT
                # covered by the outer try — wrap it so a failure raises a
                # classified LLMError (not a raw httpx exception) the
                # supervisor's `except LLMError` can handle (audit finding).
                try:
                    resp = await client.post("/chat/completions", json=payload)
                    resp.raise_for_status()
                    data = self._json_answer(resp)
                except httpx.HTTPStatusError as exc:
                    sc = exc.response.status_code
                    raise LLMError(
                        f"LLM call failed (HTTP {sc}) after event-loop recovery: {exc.response.text[:300]}",
                        transient=(sc == 429 or sc >= 500),
                    ) from exc
                except (
                    httpx.ConnectError,
                    httpx.TimeoutException,
                    httpx.ReadError,
                    httpx.RemoteProtocolError,
                ) as exc:
                    raise LLMError(
                        f"LLM call failed (network) after event-loop recovery: {exc}",
                        transient=True,
                    ) from exc
                except LLMError:
                    raise
                except Exception as exc:
                    raise LLMError(
                        f"LLM call failed after event-loop recovery: {exc}",
                        transient=False,
                    ) from exc
            else:
                logger.error("LLM call failed: %s", e, exc_info=True)
                raise LLMError(f"LLM call failed: {e}") from e
        except Exception as e:
            logger.error("LLM call failed: %s", e, exc_info=True)
            raise LLMError(f"LLM call failed: {e}") from e

        duration_ms = (time.monotonic() - start) * 1000

        response = self._parse_response(data, duration_ms)

        # ── Auto-recover from output truncation ─────────────────────────
        # finish_reason="length" means the provider cut the completion at
        # max_tokens — tool-call JSON is severed mid-string and the task
        # fails in a retry loop. Instead of telling the USER to bump
        # Settings, transparently retry once with a doubled limit. Capped at
        # 4x the configured value (or 32k) so a runaway can't balloon cost.
        # No re-entrancy guard needed: the retry is an inline client.post
        # (never a recursive chat() call), so an instance-level flag would
        # only make CONCURRENT truncating calls skip their own retry.
        if response.finish_reason == "length":
            current_cap = int(payload.get("max_tokens") or self.config.max_tokens)
            retry_cap = min(current_cap * 2, max(self.config.max_tokens * 4, 32768))
            logger.warning(
                "[LLMProvider] Response truncated at max_tokens=%d — retrying once "
                "with max_tokens=%d (model=%s; %s)",
                current_cap, retry_cap, payload.get("model"), response.output_detail(),
            )
            try:
                retry_resp = await client.post(
                    "/chat/completions",
                    json={**payload, "max_tokens": retry_cap},
                )
                retry_resp.raise_for_status()
                retry_response = self._parse_response(
                    self._json_answer(retry_resp), (time.monotonic() - start) * 1000
                )
            except Exception as retry_exc:
                logger.warning(
                    "[LLMProvider] Truncation retry failed (%s) — keeping truncated response",
                    retry_exc,
                )
            else:
                if retry_response.finish_reason != "length":
                    logger.info(
                        "[LLMProvider] Truncation retry succeeded (finish_reason=%s)",
                        retry_response.finish_reason,
                    )
                    # The first (truncated) attempt was still billed — merge
                    # its usage/cost into the retry response so cost tracking
                    # doesn't undercount the turn.
                    retry_response.usage = self._merge_usage(
                        response.usage, retry_response.usage
                    )
                    retry_response.cost_usd += response.cost_usd
                    retry_response.cost_known = retry_response.cost_known and response.cost_known
                    response = retry_response
                else:
                    logger.warning(
                        "[LLMProvider] Still truncated at max_tokens=%d — returning "
                        "truncated response; tool worker will guide chunked writes (%s)",
                        retry_cap, retry_response.output_detail(),
                    )
                    # Both attempts billed: fold the retry's usage into the
                    # truncated response we keep.
                    response.usage = self._merge_usage(
                        retry_response.usage, response.usage
                    )
                    response.cost_usd += retry_response.cost_usd
                    response.cost_known = response.cost_known and retry_response.cost_known

        return response

    # ── Streaming (OpenAI-compatible SSE, including LiteLLM proxy) ──

    @staticmethod
    def _merge_usage(base: dict[str, int], into: dict[str, int]) -> dict[str, int]:
        """Sum two provider usage dicts (keys missing from either are kept).

        Used when a turn needed more than one billed attempt (truncation
        retry) so the reported usage reflects what was actually paid.
        """
        if not base:
            return dict(into or {})
        if not into:
            return dict(base)
        merged = dict(into)
        for key, val in base.items():
            try:
                merged[key] = int(merged.get(key, 0)) + int(val)
            except (TypeError, ValueError):
                continue
        return merged

    def _chat_payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int | None,
        temperature: float | None,
        model: str | None,
        response_format: dict[str, Any] | None = None,
        reasoning: str | None = None,
    ) -> dict[str, Any]:
        """Build the OpenAI-compatible request body (hoist applied).

        *reasoning* left unset is the level of the background work this call
        is made for (``call_bounds.call_reasoning``): none for a person's
        call, so a turn's body is as it was."""
        from kazma_core.call_bounds import call_reasoning

        reasoning = call_reasoning(reasoning)
        wired = LLMProvider._strip_routing_prefix(
            model or self.config.model, self.config.base_url
        )
        from kazma_core.providers import GOOGLE_API_KEY_HEADER, google_model_id

        if str(getattr(self.config, "auth_header", "") or "") == GOOGLE_API_KEY_HEADER:
            wired = google_model_id(wired)
        from kazma_core.agent.message_authors import without_authors
        from kazma_core.agent.turn_identity import without_uids

        payload: dict[str, Any] = {
            "model": wired,
            # A turn's id and a message's author stay Kazma's: a strict
            # endpoint refuses a message field it does not know
            # (agent/turn_identity.py, agent/message_authors.py).
            "messages": hoist_system_messages(without_authors(without_uids(messages))),
            "max_tokens": max_tokens or self.config.max_tokens,
            "temperature": temperature if temperature is not None else self.config.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if response_format:
            payload["response_format"] = response_format
        if _is_qwen_api(str(self.config.base_url or "")) and len(messages) == 2:
            # The call as it was made: a chat's notes are merged into one above.
            payload["messages"] = _with_qwen_cache_marker(payload["messages"], model=str(payload["model"]),
                                                          tools=tools)
        _apply_param_fixes(
            payload, _param_fixes_for(str(self.config.base_url or ""), payload["model"]),
            openai_api=_is_openai_api(str(self.config.base_url or "")),
        )
        if reasoning == "off" and self._is_deepseek_endpoint():
            # DeepSeek thinks by default (high effort) and the reasoning
            # counts against max_tokens: a caller that sized max_tokens for
            # its answer got 1,800 tokens of reasoning and no answer (live,
            # 2026-10-26). https://api-docs.deepseek.com/guides/thinking_mode/
            payload["thinking"] = {"type": "disabled"}
        elif reasoning == "off" and _is_qwen_api(str(self.config.base_url or "")):
            # Qwen 3.5-plus and newer think by default: the intent
            # classifier's 4 s refinement waited the whole 4 s for
            # qwen3.7-plus on every gray-zone turn (the memory plan's finding
            # 12). Model Studio's switch, a top-level field of the body:
            # https://www.alibabacloud.com/help/en/model-studio/deep-thinking
            payload["enable_thinking"] = False
        elif reasoning in REASONING_EFFORTS and self._is_deepseek_endpoint():
            # Thinking stays on, at the effort asked (DeepSeek's OpenAI-format
            # field; its default is "high"): the chat's own level, chosen in
            # Settings (``agent/chat_reasoning.py``).
            payload["reasoning_effort"] = reasoning
        elif reasoning is not None and _is_google_api(str(self.config.base_url or "")):
            # Gemini's own thinking setting on Google's compatible endpoint
            # (B1b): the deep pass's level, when it is not the model's own.
            payload.update(_google_thinking(reasoning))
        return payload

    def _is_deepseek_endpoint(self) -> bool:
        return is_deepseek_api(str(self.config.base_url or ""))

    def can_turn_off_reasoning(self) -> bool:
        """Whether ``chat(reasoning=...)`` reaches this endpoint as a switch:
        ``"off"``, or an effort of :data:`REASONING_EFFORTS`.

        True for DeepSeek's own API (``"off"`` and every effort) and Qwen's
        (``"off"`` only: an effort is sent as nothing, the model's default),
        through this class's ``chat``: the providers with their own ``chat``
        take no such argument, and no other OpenAI-compatible endpoint has a
        switch Kazma knows (an unknown field can be refused).
        """
        base_url = str(self.config.base_url or "")
        return (type(self).chat is LLMProvider.chat and not self._via_gateway
                and (self._is_deepseek_endpoint() or _is_qwen_api(base_url)))

    @staticmethod
    def _delta_text(delta: Any) -> str:
        """Extract token text from an OpenAI-style ``delta`` object."""
        return text_of_parts(delta.get("content")) if isinstance(delta, dict) else ""

    @staticmethod
    async def _iter_sse_json(resp: httpx.Response, unread: list[str] | None = None) -> Any:
        """Yield parsed JSON objects from an SSE ``data:`` stream, then
        :data:`_SSE_DONE` when the stream says ``[DONE]`` (a stream that just
        stops yields no marker: the caller tells a cut from an end, FA-213).

        Lines that are no stream frame -- a body that is not a stream at all,
        a ``data:`` line that is not JSON -- go to *unread*, up to
        ``_UNREAD_MAX`` characters, so the caller can say what came instead
        (FA-211)."""
        kept = 0
        async for line in resp.aiter_lines():
            if not line:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith(":"):
                continue
            data = stripped[5:].strip() if stripped.startswith("data:") else None
            if data == "[DONE]":
                yield _SSE_DONE
                return
            if data is not None:
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    event = _NOT_JSON  # kept below as text the stream did not explain
                if event is not _NOT_JSON:
                    yield event
                    continue
            if unread is not None and kept < _UNREAD_MAX:
                unread.append(line[: _UNREAD_MAX - kept])
                kept += len(unread[-1])

    @staticmethod
    def _accumulate_tool_delta(
        acc: dict[int, dict[str, str]],
        tool_calls: list[Any],
    ) -> None:
        """Merge streaming ``delta.tool_calls`` fragments by index."""
        for item in tool_calls:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("index", 0))
            except (TypeError, ValueError):
                idx = 0
            slot = acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
            if item.get("id"):
                slot["id"] = str(item["id"])
            func = item.get("function") or {}
            if not isinstance(func, dict):
                func = {}
            if func.get("name"):
                slot["name"] = str(func["name"])
            args_piece = func.get("arguments")
            if args_piece:
                slot["arguments"] += str(args_piece)

    def _response_from_stream_acc(
        self,
        *,
        content: str,
        tool_acc: dict[int, dict[str, str]],
        finish_reason: str,
        model: str,
        usage: dict[str, Any],
        duration_ms: float,
    ) -> LLMResponse:
        """Build an LLMResponse from accumulated stream fragments."""
        fake = {
            "choices": [{
                "message": {
                    "content": content,
                    "tool_calls": [
                        {
                            "id": slot.get("id") or f"call_{idx}",
                            "type": "function",
                            "function": {
                                "name": slot.get("name") or "",
                                "arguments": slot.get("arguments") or "{}",
                            },
                        }
                        for idx, slot in sorted(tool_acc.items())
                    ] or None,
                },
                "finish_reason": finish_reason or ("tool_calls" if tool_acc else "stop"),
            }],
            "model": model or self.config.model,
            "usage": usage or {},
        }
        # Drop empty tool_calls list so _parse_response doesn't iterate None-as-missing
        if not tool_acc:
            fake["choices"][0]["message"].pop("tool_calls", None)
        return self._parse_response(fake, duration_ms)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning: str | None = None,
    ) -> Any:
        """:meth:`_chat_stream_once`, again with the provider's next key when
        it failed for its key before any text was streamed (providers stage
        4): a key that is refused, out of credit or out of requests gives way
        to the next. Once text has been streamed, a failure is the call's."""
        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            async for delta in LLMProvider.chat_stream(
                own, messages, tools, max_tokens, temperature, model, response_format, reasoning,
            ):
                yield own_key_delta(delta)
            return
        from kazma_core.provider_keys import MAX_SWITCHES

        thought = False  # thinking text was yielded by an earlier attempt
        for attempt in range(MAX_SWITCHES + 1):
            streamed, quiet = False, thought
            try:
                async for delta in self._chat_stream_once(
                    messages, tools, max_tokens, temperature, model, response_format, reasoning,
                ):
                    if getattr(delta, "content", None):
                        streamed = True
                    if getattr(delta, "thinking", None):
                        # A key's retry thinks again: what the page was sent
                        # before stays, the retry's thinking is not sent twice.
                        thought = True
                        if quiet:
                            continue
                    yield delta
                return
            except LLMError as exc:
                if streamed or attempt >= MAX_SWITCHES or not await self._switch_key_after(exc):
                    raise

    async def _chat_stream_once(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning: str | None = None,
    ) -> Any:
        """Yield ``StreamDelta`` tokens then a final delta with ``response``.

        OpenAI-compatible SSE (``stream: true``). LiteLLM proxy, OpenAI,
        DeepSeek, Groq, NIM, Ollama, LM Studio all speak this. On providers
        that reject streaming, falls back to ``chat()`` and yields one chunk.
        """
        from kazma_core.llm_stream import stream_enabled

        await self._sync_gateway_async()
        if not stream_enabled():
            resp = await self.chat(
                messages, tools, max_tokens, temperature, model, response_format,
                reasoning=reasoning,
            )
            if resp.content:
                yield StreamDelta(content=resp.content)
            yield StreamDelta(response=resp)
            return

        payload = await asyncio.to_thread(
            self._chat_payload,
            messages, tools, max_tokens, temperature, model, response_format, reasoning
        )
        payload["stream"] = True
        # Best-effort: OpenAI/LiteLLM return usage on the last chunk.
        payload["stream_options"] = {"include_usage": True}

        client = await self._get_client()
        start = time.monotonic()

        class _StreamHttpError(Exception):
            def __init__(self, status_code: int, detail: str, headers: Any = None) -> None:
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail
                self.headers = headers

        async def _run_stream(body: dict[str, Any]) -> Any:
            content_parts: list[str] = []
            thinking = ThinkFilter()
            generation = GenerationClock()  # first to last output chunk
            tool_acc: dict[int, dict[str, str]] = {}
            finish_reason = ""
            usage: dict[str, Any] = {}
            model_id = str(body.get("model") or self.config.model)
            ended = False  # [DONE] seen
            frames = 0  # JSON stream frames read
            answered = False  # a frame held a choice
            unread: list[str] = []  # what was not a stream frame (FA-211)
            async with client.stream("POST", "/chat/completions", json=body) as resp:
                if resp.status_code >= 400:
                    err_body = ""
                    try:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                    except Exception:
                        err_body = ""
                    raise _StreamHttpError(resp.status_code, err_body, getattr(resp, "headers", None))
                async for obj in self._iter_sse_json(resp, unread):
                    if obj is _SSE_DONE:
                        ended = True
                        continue
                    if not isinstance(obj, dict):
                        continue
                    frames += 1
                    if obj.get("error"):
                        err = obj["error"]
                        msg = err if isinstance(err, str) else str(
                            (err or {}).get("message") or err
                        )
                        refused = content_refusal(
                            self._describe_endpoint(), 0, err if isinstance(err, dict) else {"message": msg})
                        if refused is not None:
                            raise refused
                        raise LLMError(
                            f"LLM stream error: {msg[:300]}",
                            transient=_inband_stream_error_is_transient(err, msg),
                        )
                    if obj.get("usage"):
                        usage = obj["usage"] if isinstance(obj["usage"], dict) else usage
                    if obj.get("model"):
                        model_id = str(obj["model"])
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    answered = True
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    text = self._delta_text(delta)
                    # Output, timed for the reply's tokens per second: the
                    # answer, hidden reasoning (DeepSeek's reasoning_content,
                    # others' reasoning: output tokens too) and tool calls.
                    if isinstance(delta, dict) and (
                        text or delta.get("reasoning_content") or delta.get("reasoning")
                        or delta.get("tool_calls")
                    ):
                        reasoned = str(delta.get("reasoning_content") or delta.get("reasoning") or "")
                        generation.tick(len(text or "") + len(reasoned) + tool_delta_size(delta.get("tool_calls")),
                                        reasoning=bool(reasoned))
                    # The thinking text (its own field, reasoning parts, a
                    # think block) goes apart from the answer, never in it.
                    thought, shown = _delta_thinking(delta), ""
                    if text:
                        content_parts.append(text)
                        shown = thinking.feed(text)
                        thought += thinking.take_thinking()
                    for out in answer_deltas(shown, thought):
                        yield out
                    tcs = delta.get("tool_calls")
                    if isinstance(tcs, list) and tcs:
                        self._accumulate_tool_delta(tool_acc, tcs)
            if not frames:
                # Not one stream frame: the body was something else. A whole
                # JSON answer (a server that does not stream) is the answer;
                # anything else is named, never read as an empty answer that
                # became "hit the tool-round limit" (FA-211).
                text = "\n".join(unread)
                whole = None
                if text.strip() and len(text) < _UNREAD_MAX:
                    try:
                        whole = json.loads(text)
                    except json.JSONDecodeError:
                        whole = None
                if whole is not None:
                    response = self._parse_response(whole, (time.monotonic() - start) * 1000)
                    if response.content:
                        yield StreamDelta(content=response.content)
                    yield StreamDelta(response=response)
                    return
                raise _unusable_answer(self._describe_endpoint(), _describe_body(text))
            if not answered and not tool_acc:
                raise _unusable_answer(
                    self._describe_endpoint(), "a stream with no choices in it (no answer)"
                )
            if not ended and not finish_reason:
                # Neither [DONE] nor a finish reason: the connection closed
                # mid-answer (a close-delimited body ends like a whole one).
                # The fragment was saved as the complete reply, with no
                # warning (2026-11, FA-213). Transient, so the supervisor asks
                # again -- without re-streaming what was shown (§29F).
                raise LLMError(
                    f"LLM stream ended before the answer did ({len(''.join(content_parts))} "
                    "characters, no [DONE], no finish reason)",
                    transient=True,
                    kind="stream_truncated",
                )
            duration_ms = (time.monotonic() - start) * 1000
            shown = thinking.finish(cut=finish_reason == "length")
            for out in answer_deltas(shown, thinking.take_thinking()):
                yield out
            if thinking.retracted:
                yield StreamDelta(retract=thinking.retracted)
            assembled = self._response_from_stream_acc(
                content="".join(content_parts),
                tool_acc=tool_acc,
                finish_reason=finish_reason,
                model=model_id,
                usage=usage,
                duration_ms=duration_ms,
            )
            assembled.generation_ms, assembled.generation_tokens = generation.timing(usage)
            yield StreamDelta(response=assembled)

        # S3-2 (2026-08-30 incident): if this stream dies AFTER deltas were
        # already yielded downstream, a fallback must NOT re-yield content —
        # the consumer appends, so a full-text re-yield paints the incident's
        # duplicated prefix ("The proposal turn is The proposal turn is …").
        # The authoritative full text reaches the client via the final
        # response delta + turn_complete (replace semantics).
        _emitted_any = False
        _rate_retries = 0
        _rate_waited = 0.0
        while True:
            try:
                async for delta in _run_stream(payload):
                    if delta.content:
                        _emitted_any = True
                    yield delta
                return
            except _StreamHttpError as e:
                detail = e.detail or ""
                status_code = e.status_code
                # A 429 answers before any token: wait what the provider asks
                # and try again, as the blocking path does (FA-214: one 429
                # ended the turn, and the supervisor does not retry a
                # rate_limit_exhausted error on the same provider).
                if (
                    status_code == 429
                    and not _emitted_any
                    and not _is_balance_exhausted(detail)
                    and _rate_retries < _RATE_LIMIT_RETRIES
                ):
                    _wait = _rate_limit_wait(e.headers, _rate_retries)
                    _rate_retries += 1
                    logger.warning(
                        "[LLMProvider] stream rate limited (429): retry %d/%d in %.1fs",
                        _rate_retries, _RATE_LIMIT_RETRIES, _wait,
                    )
                    await asyncio.sleep(_wait)
                    _rate_waited += _wait
                    continue
                detail_lower = detail.lower()
                logger.warning(
                    "[LLMProvider] stream HTTP %s: %s",
                    status_code,
                    detail[:300],
                )

                # Unknown field `stream_options` — retry stream without it.
                if (
                    status_code in (400, 422)
                    and "stream_options" in detail_lower
                    and "stream_options" in payload
                ):
                    payload.pop("stream_options", None)
                    try:
                        async for delta in _run_stream(payload):
                            yield delta
                        return
                    except Exception as retry_exc:
                        logger.warning(
                            "[LLMProvider] stream retry without stream_options failed: %s",
                            retry_exc,
                        )

                refused = content_refusal(self._describe_endpoint(), status_code, detail)
                if refused is not None:
                    raise refused from e

                # 4xx (except 429): fall back to blocking chat() which already
                # classifies 404-function, context overflow, schema errors.
                if status_code != 429 and status_code < 500:
                    logger.info(
                        "[LLMProvider] streaming rejected (HTTP %s) — falling back to chat()",
                        status_code,
                    )
                    resp = await self.chat(
                        messages, tools, max_tokens, temperature, model, response_format,
                        reasoning=reasoning,
                    )
                    if resp.content and not _emitted_any:
                        yield StreamDelta(content=resp.content)
                    yield StreamDelta(response=resp)
                    return

                # An empty balance is permanent, whatever status it arrives under
                # (Z.AI sends 429). transient=True here is what made the turn
                # retry and then tell the operator to send the message again —
                # advice that cannot ever work (2026-09-16).
                if _is_balance_exhausted(detail):
                    raise LLMError(
                        f"The {self._describe_endpoint()} account has no credit left "
                        f"(model {payload.get('model') or '<unset>'!r}). This will not "
                        f"clear by retrying — top up that provider, or switch to "
                        f"another in Settings → Providers. Provider said: "
                        f"{detail[:200]}",
                        transient=False,
                    ) from e

                if status_code == 429:
                    raise LLMError(
                        f"LLM rate-limited: {_rate_retries + 1} attempts over "
                        f"{_rate_waited:.0f}s: {detail[:300]}",
                        transient=True,
                        kind="rate_limit_exhausted",
                        attempts=_rate_retries + 1,
                        waited_s=_rate_waited,
                    ) from e
                raise LLMError(
                    f"LLM stream failed (HTTP {status_code}): {detail[:300]}",
                    transient=True,
                ) from e
            except LLMError:
                raise
            except (
                httpx.ConnectError,
                httpx.TimeoutException,
                httpx.ReadError,
                httpx.RemoteProtocolError,
            ) as e:
                if self._via_gateway:
                    try:
                        from kazma_core.llm_gateway import get_litellm_gateway

                        if (await asyncio.to_thread(get_litellm_gateway)).fallback_direct:
                            logger.warning(
                                "LiteLLM stream failed (%s) — falling back to blocking chat()",
                                type(e).__name__,
                            )
                            resp = await self.chat(
                                messages, tools, max_tokens, temperature, model, response_format,
                                reasoning=reasoning,
                            )
                            # S3-2: never re-yield content on top of partials the
                            # dead stream already emitted (duplicated-prefix bug).
                            if resp.content and not _emitted_any:
                                yield StreamDelta(content=resp.content)
                            yield StreamDelta(response=resp)
                            return
                    except LLMError:
                        raise
                    except Exception:
                        logger.debug("LiteLLM stream direct fallback failed", exc_info=True)
                raise LLMError(
                    f"LLM stream failed (network): {e}",
                    transient=True,
                ) from e
            except Exception as e:
                logger.error("[LLMProvider] stream failed: %s", e, exc_info=True)
                raise LLMError(f"LLM stream failed: {e}", transient=False) from e

    def _json_answer(self, resp: httpx.Response) -> Any:
        """The provider's answer body as JSON, or :class:`LLMError` naming what
        it sent instead (FA-211: a 200 whose body was not JSON was raised as
        "LLM call failed: Expecting value", and on the stream path read as an
        empty answer, then reported as the step limit)."""
        try:
            return resp.json()
        except ValueError as exc:  # json.JSONDecodeError, and a body not UTF-8
            raise _unusable_answer(
                self._describe_endpoint(), _describe_body(_body_text(resp))
            ) from exc

    def _parse_response(self, data: Any, duration_ms: float) -> LLMResponse:
        """Parse the OpenAI-format response into an LLMResponse.

        A body with no answer in it -- not an object, an ``error`` instead, no
        ``choices`` -- raises :class:`LLMError` ``unusable_answer``: read as an
        empty answer, it became "hit the tool-round limit" (FA-211).
        """
        problem = _answer_problem(data)
        if problem:
            raise _unusable_answer(self._describe_endpoint(), problem)
        choice = data["choices"][0]
        message = choice.get("message") or {}
        finish_reason = choice.get("finish_reason", "")

        # Reasoning a provider sent inside the content is not the answer.
        content, hidden = split_reasoning(text_of_parts(message.get("content")), cut=finish_reason == "length")
        hidden_chars = len(hidden) or len(str(message.get("reasoning_content") or message.get("reasoning") or ""))
        thought = thinking_text(
            (str(message.get("reasoning_content") or message.get("reasoning") or ""),
             thinking_of_parts(message.get("content"))),
            hidden, content)
        tool_calls: list[ToolCall] = []

        for tc in message.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            func = tc.get("function", {})
            args_raw = func.get("arguments", "{}")
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                if not isinstance(args, dict):
                    # Model emitted a bare list/string instead of an object —
                    # the registry would splat it into nothing. Keep it
                    # visible so validation can produce a corrective error.
                    logger.warning(
                        "[LLMProvider] Tool call '%s' arguments are not a JSON object: %r",
                        func.get("name", "?"), str(args)[:200],
                    )
                    args = {"_malformed": args}
            except json.JSONDecodeError:
                # Truncated/malformed JSON (common with DeepSeek on long
                # contexts). Log the raw payload for diagnosis; the tool
                # registry will reject it with a corrective message.
                logger.warning(
                    "[LLMProvider] Tool call '%s' has unparseable arguments JSON: %r",
                    func.get("name", "?"), str(args_raw)[:500],
                )
                args = {"raw": args_raw}

            tool_calls.append(
                ToolCall(
                    id=tc.get("id", ""),
                    name=func.get("name", ""),
                    arguments=args,
                )
            )

        usage = data.get("usage", {}) or {}
        refused = refused_by_finish(self._describe_endpoint(), finish_reason, content, tool_calls)
        if refused is not None:
            raise refused
        counts = token_counts(usage)
        if counts.cached:
            logger.info(
                "[LLMProvider] prompt cache hit cached_tokens=%s / prompt=%s",
                counts.cached,
                counts.prompt,
            )

        cost, cost_known = self._call_cost(usage)

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            model=data.get("model", self.config.model),
            usage=usage,
            cost_usd=round(cost, 6),
            cost_known=cost_known,
            duration_ms=round(duration_ms, 1),
            reasoning_chars=hidden_chars,
            thinking=thought,
        )

    async def _retry_refused_parameters(
        self, client: Any, payload: dict[str, Any], status_code: int, detail: str, start: float,
    ) -> LLMResponse | None:
        """The answer once the fields the provider refused are fixed
        (:func:`_refused_parameter`), or None when it refused none of them.
        A retry refused again for another field fixes that one too; a field
        already fixed is never retried. A refusal on the retry for any other
        reason raises as the first would have."""
        applied: set[str] = set()
        while True:
            fix = _refused_parameter(status_code, detail)
            if fix is None or fix in applied:
                return None if not applied else self._raise_refused(status_code, detail)
            applied.add(fix)
            model = str(payload.get("model") or self.config.model or "")
            _remember_param_fix(str(self.config.base_url or ""), model, fix)
            logger.warning(
                "[LLMProvider] %s refused a request field for model %s (%s): asking again without it",
                self._describe_endpoint(), model, fix,
            )
            _apply_param_fixes(payload, {fix})
            try:
                resp = await client.post("/chat/completions", json=payload)
                resp.raise_for_status()
            except httpx.HTTPStatusError as again:
                status_code = again.response.status_code
                try:
                    detail = again.response.text
                except Exception:  # noqa: BLE001 - a body that cannot be read is no detail
                    detail = ""
                continue
            except httpx.TransportError as e:
                # Raised inside chat()'s HTTPStatusError handler, so its own
                # network handlers never see it: classified here (§3).
                raise LLMError(f"LLM call failed (network): {e}", transient=True) from e
            data = self._json_answer(resp)
            return self._parse_response(data, (time.monotonic() - start) * 1000)

    def _raise_refused(self, status_code: int, detail: str) -> LLMResponse:
        # A request asked again without a refused field may be refused by the
        # content filter this time (found by the widened gate, the review of
        # d3ae5b2c8, N5).
        raise content_refusal(self._describe_endpoint(), status_code, detail) or LLMError(
            f"LLM call failed (HTTP {status_code}): {str(detail or '')[:300]}",
            transient=_http_status_is_transient(status_code),
        )

    def _call_cost(self, usage: dict[str, Any]) -> tuple[float, bool]:
        """(dollars, known) for a call's *usage* (kazma_core.model_prices):
        what the provider reported, else the configured price, else unknown."""
        from kazma_core.model_prices import reported_cost

        reported = reported_cost(usage, self.config.base_url or "")
        if reported is not None:
            return reported, True
        inp, outp = self.config.input_cost_per_1m, self.config.output_cost_per_1m
        if inp is None or outp is None:
            return 0.0, False
        return cost_from_usage(
            usage, input_cost_per_1m=inp, output_cost_per_1m=outp,
            cached_input_cost_per_1m=self.config.cached_input_cost_per_1m), True

    async def _retry_direct_after_gateway_fail(
        self, payload: dict[str, Any], exc: BaseException
    ) -> LLMResponse | None:
        """If the LiteLLM proxy is down and fallback_direct is on, one direct retry."""
        if type(self) is not LLMProvider or not self._via_gateway:
            return None
        try:
            from kazma_core.llm_gateway import get_litellm_gateway

            if not (await asyncio.to_thread(get_litellm_gateway)).fallback_direct:
                return None
        except Exception:
            return None
        logger.warning(
            "LiteLLM proxy unreachable (%s) — retrying direct %s",
            type(exc).__name__,
            self._direct_base_url,
        )
        self.reconfigure(
            base_url=self._direct_base_url, api_key=self._direct_api_key
        )
        self._via_gateway = False
        try:
            start = time.monotonic()
            client = await self._get_client()
            resp = await client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = self._json_answer(resp)
            duration_ms = (time.monotonic() - start) * 1000
            return self._parse_response(data, duration_ms)
        except Exception as retry_exc:
            logger.error("LiteLLM direct fallback also failed: %s", retry_exc)
            return None

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def reconfigure(
        self,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        *,
        _egress_only: bool = False,
    ) -> None:
        """Reconfigure the provider at runtime (e.g. after provider switch).

        Closes the existing HTTP client so the next request uses the new config.
        All parameters are optional — only provided values are updated.

        ``base_url`` and ``api_key`` also update the **direct** (pre-gateway)
        values. That is load-bearing, not bookkeeping: every ``chat()`` starts
        with :meth:`_sync_gateway`, which recomputes egress from
        ``_direct_base_url`` / ``_direct_api_key`` and reconfigures from the
        result. Updating only ``config`` meant a runtime credential change
        survived exactly until the next call and then silently reverted to the
        construction-time key — a provider that looked correctly configured and
        kept answering 401.

        ``_egress_only`` is for :meth:`_sync_gateway` itself, which is applying
        a *computed* egress rewrite (possibly a LiteLLM proxy URL and its key)
        and must not overwrite the operator's direct configuration with it.
        """
        changed = False
        if base_url is not None:
            normalized = normalize_provider_url(base_url)
            logger.info("reconfigure: raw=%s normalized=%s", base_url, normalized)
            self.config.base_url = normalized
            if not _egress_only:
                self._direct_base_url = normalized
            changed = True
        if model is not None:
            self.config.model = normalize_model_name(model, self.config.base_url)
            changed = True
        if api_key is not None:
            self.config.api_key = api_key
            if not _egress_only:
                self._direct_api_key = api_key
            changed = True

        if changed:
            # Force client recreation on next request — always aclose the old
            # client (audit H9); relying on GC leaks sockets/FDs under frequent
            # Settings provider switches.
            old = self._http
            self._http = None
            self._baked_auth = None
            if old is not None:
                try:
                    import asyncio

                    from kazma_core.eventloop import run_coroutine_sync

                    try:
                        loop = asyncio.get_running_loop()
                        task = loop.create_task(old.aclose())
                        # Keep a strong reference so CPython doesn't GC the
                        # task before aclose runs ("Task was destroyed but it
                        # is pending!"); drop once done (audit finding).
                        self._pending_closes.add(task)
                        task.add_done_callback(self._pending_closes.discard)
                    except RuntimeError:
                        # No running loop (sync context / tests) — best-effort.
                        try:
                            run_coroutine_sync(old.aclose(), name="kazma-llm-client-close")
                        except Exception:
                            pass
                except Exception as exc:
                    logger.debug("LLMProvider reconfigure aclose failed: %s", exc)
            logger.info(
                "LLMProvider reconfigured: base_url=%s model=%s api_key=%s",
                self.config.base_url,
                self.config.model,
                "(set)" if self.config.api_key else "(empty)",
            )


#: What :meth:`LLMProvider._iter_sse_json` yields for ``data: [DONE]``.
_SSE_DONE = object()

#: Characters of a body that was no stream kept to name it (and to read a
#: whole JSON answer from a server that does not stream).
_UNREAD_MAX = 1_000_000


#: A ``data:`` line that is not JSON (``None`` is a JSON value).
_NOT_JSON = object()


def _body_text(resp: httpx.Response) -> str:
    try:
        return resp.text
    except LookupError:  # a charset Python does not know: describe the bytes
        return repr(resp.content[:120])
    except httpx.StreamError:  # the body was never read
        return ""


def _describe_body(text: str) -> str:
    """What a provider sent instead of an answer, for the owner: its kind and
    its first words (redacted, one line)."""
    from kazma_core.errors import redact_secrets

    body = (text or "").strip()
    if not body:
        return "an empty body"
    sample = redact_secrets(" ".join(body.split()))[:80]
    if body[:1] == "<":
        return f"an HTML page (it began: {sample!r})"
    return f"text that is not JSON (it began: {sample!r})"


def _answer_problem(data: Any) -> str:
    """Why *data* holds no answer, or ``""`` when it holds one."""
    if not isinstance(data, dict):
        return f"JSON that is not an answer ({type(data).__name__})"
    err = data.get("error")
    if err:
        msg = err if isinstance(err, str) else (err.get("message") if isinstance(err, dict) else None) or err
        return f"an error instead of an answer: {str(msg)[:200]}"
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return "an answer with no choices in it"
    return ""


def _unusable_answer(endpoint: str, answer: str) -> "LLMError":
    """The provider answered, but not with a model answer. Transient: a proxy
    error page or an overloaded server passes, and another model may answer
    (failover)."""
    logger.warning("[LLMProvider] %s sent %s", endpoint, answer)
    return LLMError(
        f"The provider at {endpoint} sent {answer}",
        transient=True,
        kind="unusable_answer",
        answer=answer,
    )


class LLMError(Exception):
    """Raised when an LLM API call fails.

    The ``transient`` flag classifies a failure so callers (notably the
    supervisor retry loop) can decide whether a retry is worthwhile:

    * ``transient=True`` — network blips, timeouts, mid-stream read errors,
      rate-limiting (429). Retrying may succeed.
    * ``transient=False`` — 4xx content/auth/schema errors. Retrying with
      the same request will fail identically; fail fast instead.

    Defaults to ``False`` (fail-closed: unknown errors are NOT retried) so
    that pre-existing ``LLMError(...)`` call sites keep their old behavior.

    The optional ``kind`` tag gives watchdog/supervision layers a stable
    machine-readable classification (``""`` = unclassified):

    * ``"context_overflow"`` — the provider rejected the request because the
      prompt exceeds the model's context window. NOT retryable as-is; the
      correct recovery is compact-and-retry, so it is raised with
      ``transient=False`` but is distinguishable from content/schema errors.
    * ``"rate_limit_exhausted"`` — 429 after the provider's own bounded
      Retry-After backoff. Still ``transient=True`` (failover may try another
      model) but the supervisor must not re-retry the same provider.
    * ``"unusable_answer"`` — the provider answered, with something that is
      no model answer (not JSON, an error, no choices); ``answer`` says what.
    * ``"stream_truncated"`` — the stream closed before the answer ended.
    * ``"content_refused"`` — the provider's content filter refused the
      message. Permanent on that provider; a backup of another vendor may
      answer (``agent.content_refusal``).
    * ``"daily_limit"`` — not sent: the person the call is for reached their
      daily limit (Spaces S2-02, ``spaces.daily_limits``).
    * ``"model_not_allowed"`` — not sent: the model is not one the person the
      call is for may use (Spaces S2-03, ``spaces.person_models``).
    * ``"own_key_unreadable"`` — not sent: whether the person the call is for
      uses a key of their own could not be read (Spaces S2-04,
      ``spaces.own_keys``); the install's key is never used in its place.
    """

    def __init__(
        self, *args: Any, transient: bool = False, kind: str = "",
        attempts: int = 0, waited_s: float = 0.0, answer: str = "",
    ) -> None:
        super().__init__(*args)
        self.transient = bool(transient)
        self.kind = str(kind or "")
        #: For ``content_refused``: a backup of another vendor was asked too.
        self.backup_tried = False
        #: For ``unusable_answer``: what the provider sent instead (FA-211).
        self.answer = str(answer or "")
        #: For ``rate_limit_exhausted``: the requests the provider refused and
        #: the seconds waited between them (0 when not counted).
        self.attempts = int(attempts or 0)
        self.waited_s = float(waited_s or 0.0)
