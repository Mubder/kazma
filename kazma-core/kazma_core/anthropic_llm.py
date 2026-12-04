"""Anthropic Messages API provider — native Claude support.

The generic ``LLMProvider`` always sends ``Authorization: Bearer`` to
``/chat/completions``, which Anthropic's native API rejects. This class
talks to the Anthropic ``/v1/messages`` endpoint with the correct
``x-api-key`` + ``anthropic-version`` headers and the Messages schema
(system is top-level, content is a list of typed blocks, tool calls use
``tool_use``/``tool_result`` blocks).

It implements the same ``chat(...)`` interface as ``LLMProvider`` so the
agent loop needs no changes. ``model_registry.get_client()`` returns it
when the active provider is ``"anthropic"``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

import httpx

from kazma_core.llm_provider import (
    LLMConfig,
    LLMError,
    LLMProvider,
    LLMResponse,
    ToolCall,
    content_refusal,
    cost_from_usage,
    refused_by_finish,
    own_key_answer,
    own_key_delta,
    retry_after_seconds,
)
from kazma_core.llm_stream import GenerationClock, StreamDelta, answer_deltas
from kazma_core.reasoning_text import ThinkFilter, split_reasoning
from kazma_core.call_bounds import bound_request
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

# Per-model output-token ceilings (Anthropic 400s when max_tokens exceeds
# the model's cap). Kazma's global default (16384) is over the cap for the
# Claude 3 family, so clamp before sending. Unknown models pass through.
_MAX_OUTPUT_TOKENS: dict[str, int] = {
    "claude-3-haiku": 4096,
    "claude-3-sonnet": 4096,
    "claude-3-opus": 4096,
    "claude-3-5-haiku": 8192,
    "claude-3-5-sonnet": 8192,
    "claude-3-7-sonnet": 64000,
}


def _clamp_max_tokens(model: str, requested: int) -> int:
    """Clamp ``max_tokens`` to the model's output ceiling when known."""
    m = (model or "").lower()
    for prefix, cap in _MAX_OUTPUT_TOKENS.items():
        if m.startswith(prefix):
            return min(int(requested), cap)
    return int(requested)

_API_BASE = "https://api.anthropic.com/v1"
_ANTHROPIC_VERSION = "2023-06-01"

# Claude model → approx cost per 1M tokens (USD), input/output. Update as
# Anthropic changes pricing. Used only for cost accounting, not billing.
_MODEL_COSTS: dict[str, tuple[float, float]] = {
    "claude-opus-4": (15.0, 75.0),
    "claude-sonnet-4": (3.0, 15.0),
    "claude-3-7-sonnet": (3.0, 15.0),
    "claude-3-5-sonnet": (3.0, 15.0),
    "claude-3-5-haiku": (0.8, 4.0),
    "claude-3-opus": (15.0, 75.0),
    "claude-3-haiku": (0.25, 1.25),
}


class AnthropicProvider(LLMProvider):
    """Native Anthropic Messages API client."""

    #: No reasoning switch: Anthropic's extended thinking is not sent, so a
    #: call's level (``call_bounds``) leaves the model's own default.
    reasoning_switch = False

    def __init__(self, config: LLMConfig | None = None) -> None:
        super().__init__(config)
        self.config.base_url = _API_BASE
        if not self.config.api_key or self.config.api_key == "not-needed":
            self.config.api_key = os.getenv("ANTHROPIC_API_KEY", "")
        self._http: httpx.AsyncClient | None = None
        logger.info("AnthropicProvider initialized: model=%s", self.config.model)

    async def _get_client(self) -> httpx.AsyncClient:
        # Recreate if closed externally too (mirror LLMProvider._get_client) —
        # a bare `is None` check reused a dead client after external close
        # (audit finding).
        if self._http is None or getattr(self._http, "is_closed", False):
            self._http = httpx.AsyncClient(
                base_url=_API_BASE,
                headers={
                    "x-api-key": self.config.api_key,
                    "anthropic-version": _ANTHROPIC_VERSION,
                    "Content-Type": "application/json",
                    **self.config.extra_headers,
                },
                timeout=httpx.Timeout(self.config.timeout, connect=10.0),
                verify=shared_ssl_context(),
                # A background call's own bound (call_bounds, B1).
                event_hooks={"request": [bound_request]},
            )
        return self._http

    # ── Format translation ───────────────────────────────────────────

    @staticmethod
    def _split_system(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        """Pull leading system messages into a single top-level system string.

        Anthropic puts system content at the top level, not in the message
        list. Concatenate all role=system entries.
        """
        system_parts: list[str] = []
        convo: list[dict[str, Any]] = []
        for m in messages:
            if m.get("role") == "system":
                c = m.get("content")
                if isinstance(c, str):
                    system_parts.append(c)
                elif isinstance(c, list):
                    for block in c:
                        if isinstance(block, dict) and block.get("type") == "text":
                            system_parts.append(block.get("text", ""))
            else:
                convo.append(m)
        return "\n\n".join(system_parts), convo

    @staticmethod
    def _tool_use_blocks(m: dict[str, Any]) -> list[dict[str, Any]]:
        """OpenAI assistant ``tool_calls`` → Anthropic ``tool_use`` blocks."""
        blocks: list[dict[str, Any]] = []
        for tc in m.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments")
            if raw_args in (None, ""):
                parsed: Any = {}
            elif isinstance(raw_args, str):
                try:
                    parsed = json.loads(raw_args)
                except json.JSONDecodeError:
                    parsed = {"_raw": raw_args}
            else:
                parsed = raw_args
            blocks.append({
                "type": "tool_use",
                "id": str(tc.get("id") or ""),
                "name": str(fn.get("name") or ""),
                "input": parsed if isinstance(parsed, dict) else {"_raw": str(raw_args)},
            })
        return blocks

    @staticmethod
    def _convert_message(m: dict[str, Any]) -> dict[str, Any]:
        """Convert one OpenAI-format message to Anthropic content-block form.

        The Kazma agent loop emits standard OpenAI tool traffic — one
        ``role:"tool"`` dict per tool result plus assistant messages carrying
        ``tool_calls``. Anthropic requires tool results as ``tool_result``
        blocks inside a USER message and prior assistant ``tool_use`` blocks;
        passing the OpenAI shapes through verbatim 400s the first tool turn.
        """
        role = m.get("role", "user")
        content = m.get("content")

        # OpenAI tool result → tool_result block(s) inside a USER turn.
        if role == "tool":
            if isinstance(content, list):
                result_content: Any = content
            elif isinstance(content, str):
                result_content = content
            elif content is None:
                result_content = ""
            else:
                result_content = json.dumps(content)
            return {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": str(m.get("tool_call_id") or ""),
                    "content": result_content,
                }],
            }

        tool_use = AnthropicProvider._tool_use_blocks(m)

        # Already a list of blocks (multimodal) — coerce block types.
        if isinstance(content, list):
            blocks: list[dict[str, Any]] = []
            for b in content:
                if not isinstance(b, dict):
                    continue
                btype = b.get("type")
                if btype == "text":
                    blocks.append({"type": "text", "text": b.get("text", "")})
                elif btype == "image_url":
                    # OpenAI image_url → Anthropic image source.
                    url = (b.get("image_url") or {}).get("url", "")
                    if url.startswith("data:"):
                        header, _, b64 = url.partition(",")
                        media = header.split(";")[0].split(":")[-1] or "image/png"
                        blocks.append({
                            "type": "image",
                            "source": {"type": "base64", "media_type": media, "data": b64},
                        })
                    elif url.startswith(("http://", "https://")):
                        # Anthropic Messages accepts remote image sources
                        # ({"type": "url"}). Dropping them silently made
                        # vision requests lose every non-inline image.
                        blocks.append({
                            "type": "image",
                            "source": {"type": "url", "url": url},
                        })
                elif btype == "tool_result":
                    blocks.append(b)
                elif btype == "tool_use":
                    blocks.append(b)
            blocks.extend(tool_use)
            return {"role": role, "content": blocks or [{"type": "text", "text": ""}]}

        # Plain string content (± tool_calls on the assistant turn).
        text = content if isinstance(content, str) else json.dumps(content)
        if tool_use:
            blocks = ([{"type": "text", "text": text}] if text else []) + tool_use
            return {"role": role, "content": blocks}
        return {"role": role, "content": text}

    @staticmethod
    def _merge_consecutive(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Coalesce adjacent same-role messages (Anthropic requires alternation).

        One ``role:"tool"`` message per tool result converts to N consecutive
        user turns (often right after a real user message); every parallel
        ``tool_use``'s result must also sit in a single user turn.
        """

        def _as_blocks(c: Any) -> list[dict[str, Any]]:
            if isinstance(c, list):
                return [b for b in c if isinstance(b, dict)]
            if isinstance(c, str) and c:
                return [{"type": "text", "text": c}]
            if c is None or c == "":
                return []
            return [{"type": "text", "text": json.dumps(c)}]

        merged: list[dict[str, Any]] = []
        for msg in messages:
            if merged and merged[-1].get("role") == msg.get("role"):
                prev = merged[-1]
                pc, cc = prev.get("content"), msg.get("content")
                if isinstance(pc, str) and isinstance(cc, str):
                    prev["content"] = (pc + "\n\n" + cc) if (pc and cc) else (pc or cc)
                else:
                    prev["content"] = _as_blocks(pc) + _as_blocks(cc)
                continue
            merged.append(dict(msg))
        return merged

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert OpenAI function-tool defs to Anthropic's tool schema."""
        out: list[dict[str, Any]] = []
        for t in tools:
            if t.get("type") == "function":
                fn = t.get("function") or {}
                out.append({
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                })
            elif "name" in t:  # already Anthropic-shaped
                out.append(t)
        return out

    # ── Main chat call ───────────────────────────────────────────────

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """:meth:`_chat_once`, again with the provider's next key when one
        fails for its key (providers stage 4, ``LLMProvider._with_key_switches``)."""
        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            return own_key_answer(
                await AnthropicProvider.chat(own, messages, tools, max_tokens, temperature, model, response_format))
        return await self._with_key_switches(
            self._chat_once, messages, tools, max_tokens, temperature, model, response_format,
        )

    async def _chat_once(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Send a Messages-API request and return an :class:`LLMResponse`.

        ``response_format`` is accepted for signature parity with
        ``LLMProvider.chat`` (structured outputs). Anthropic Messages has
        no equivalent field — it is ignored here.
        """
        _ = response_format
        from kazma_core.prompt_cache import build_anthropic_system, pack_system_messages, stamp_anthropic_tool_cache

        packed = pack_system_messages(messages)
        system = build_anthropic_system(packed)
        convo = [
            m for m in packed
            if isinstance(m, dict) and m.get("role") not in ("system", "developer")
        ]
        payload: dict[str, Any] = {
            "model": model or self.config.model,
            "max_tokens": _clamp_max_tokens(
                model or self.config.model, max_tokens or self.config.max_tokens
            ),
            "temperature": temperature if temperature is not None else self.config.temperature,
            "messages": self._merge_consecutive(
                [self._convert_message(m) for m in convo]
            ),
        }
        if system:
            payload["system"] = system
        anthropic_tools = self._convert_tools(tools) if tools else None
        if anthropic_tools:
            payload["tools"] = stamp_anthropic_tool_cache(anthropic_tools)

        client = await self._get_client()
        start = time.monotonic()
        try:
            resp = await client.post("/messages", json=payload)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            body = ""
            try:
                body = exc.response.text[:400]
            except Exception:  # noqa: BLE001
                pass
            # Mirror LLMProvider: 429 is transient with bounded Retry-After
            # backoff here; kind=rate_limit_exhausted so the supervisor does
            # not re-retry this provider (failover may still fire).
            if status_code == 429:
                retry_after = retry_after_seconds(
                    exc.response.headers if exc.response is not None else None
                )
                logger.warning(
                    "[Anthropic] Rate limited (429) — retrying after %.1fs",
                    retry_after,
                )
                for retry_attempt in range(3):
                    await asyncio.sleep(retry_after * (1.5 ** retry_attempt))
                    try:
                        resp = await client.post("/messages", json=payload)
                        if resp.status_code != 429:
                            resp.raise_for_status()
                            data = resp.json()
                            return self._parse_response(data, payload["model"], start)
                    except httpx.HTTPStatusError as retry_err:
                        sc = (
                            retry_err.response.status_code
                            if retry_err.response is not None
                            else 0
                        )
                        if sc != 429:
                            _detail = ""
                            try:
                                _detail = retry_err.response.text[:300]
                            except Exception:
                                _detail = ""
                            raise LLMError(
                                f"Anthropic API error during 429 backoff "
                                f"(HTTP {sc}): {_detail}",
                                transient=(sc >= 500),
                            ) from retry_err
                        continue
                raise LLMError(
                    f"Anthropic rate-limited after 3 retries: {body}",
                    transient=True,
                    kind="rate_limit_exhausted",
                ) from exc
            transient = status_code >= 500
            refused = content_refusal("Anthropic", status_code, body)
            if refused is not None:
                raise refused from exc
            # Context overflow must carry kind="context_overflow" so the
            # watchdog routes to compaction instead of failing the turn
            # (mirrors the generic provider's marker list).
            # A bare 413 needs no marker: "Payload Too Large" is what the status
            # means, and here the payload is the prompt. Mirrors the generic
            # provider, where matching one vendor's wording missed another's.
            if status_code == 413 or (
                status_code in (400, 422)
                and any(
                    marker in body.lower()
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
                    "[Anthropic] context overflow (HTTP %s): %s", status_code, body[:200]
                )
                raise LLMError(
                    f"Anthropic prompt exceeds context window (HTTP {status_code}): "
                    f"{body[:300]}",
                    transient=False,
                    kind="context_overflow",
                ) from exc
            logger.error("[Anthropic] HTTP %d: %s", status_code, body)
            raise LLMError(
                f"Anthropic API error (HTTP {status_code}): {body}",
                transient=transient,
            ) from exc
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.ReadError,
            httpx.RemoteProtocolError,
        ) as exc:
            logger.error("[Anthropic] network failure: %s", exc)
            raise LLMError(
                f"Anthropic request failed (network): {exc}", transient=True
            ) from exc
        except Exception as exc:
            logger.error("[Anthropic] request failed: %s", exc)
            raise LLMError(
                f"Anthropic request failed: {exc}", transient=False
            ) from exc

        data = resp.json()
        return self._parse_response(data, payload["model"], start)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> Any:
        """Native Anthropic SSE (``stream: true`` on ``/messages``)."""
        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            async for delta in AnthropicProvider.chat_stream(
                own, messages, tools, max_tokens, temperature, model, response_format,
            ):
                yield own_key_delta(delta)
            return
        from kazma_core.llm_stream import stream_enabled

        if not stream_enabled():
            resp = await self.chat(
                messages, tools, max_tokens, temperature, model, response_format
            )
            if resp.content:
                yield StreamDelta(content=resp.content)
            yield StreamDelta(response=resp)
            return

        from kazma_core.prompt_cache import build_anthropic_system, pack_system_messages, stamp_anthropic_tool_cache

        packed = pack_system_messages(messages)
        system = build_anthropic_system(packed)
        convo = [
            m for m in packed
            if isinstance(m, dict) and m.get("role") not in ("system", "developer")
        ]
        payload: dict[str, Any] = {
            "model": model or self.config.model,
            "max_tokens": _clamp_max_tokens(
                model or self.config.model, max_tokens or self.config.max_tokens
            ),
            "temperature": temperature if temperature is not None else self.config.temperature,
            "messages": self._merge_consecutive(
                [self._convert_message(m) for m in convo]
            ),
            "stream": True,
        }
        if system:
            payload["system"] = system
        anthropic_tools = self._convert_tools(tools) if tools else None
        if anthropic_tools:
            payload["tools"] = stamp_anthropic_tool_cache(anthropic_tools)

        client = await self._get_client()
        start = time.monotonic()
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        current_tool: dict[str, Any] | None = None
        stop_reason = ""
        usage_in = 0
        usage_out = 0
        cache_read = 0
        cache_written = 0
        thinking = ThinkFilter()
        generation = GenerationClock()  # first to last output chunk
        # Duplicated-prefix invariant (§29F): once any user-visible delta has
        # been emitted, a recovery attempt of the same call must not emit
        # content again — the authoritative text arrives via the final
        # response / turn_complete replace-paint.
        _emitted_any = False

        try:
            async with client.stream("POST", "/messages", json=payload) as resp:
                if resp.status_code >= 400:
                    body = ""
                    try:
                        body = (await resp.aread()).decode("utf-8", errors="replace")
                    except Exception:
                        body = ""
                    transient = resp.status_code == 429 or resp.status_code >= 500
                    refused = content_refusal("Anthropic", resp.status_code, body)
                    if refused is not None:
                        raise refused
                    raise LLMError(
                        f"Anthropic stream error (HTTP {resp.status_code}): {body[:400]}",
                        transient=transient,
                    )
                event_name = ""
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    stripped = line.strip()
                    if stripped.startswith("event:"):
                        event_name = stripped[6:].strip()
                        continue
                    if not stripped.startswith("data:"):
                        continue
                    raw = stripped[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    etype = event_name or str(data.get("type") or "")
                    if etype == "message_start":
                        # Anthropic reports input tokens on message_start only
                        # (message_delta carries output tokens) — reading them
                        # here keeps streamed usage/cost from undercounting.
                        msg_usage = (data.get("message") or {}).get("usage") or {}
                        if msg_usage.get("input_tokens") is not None:
                            usage_in = int(msg_usage.get("input_tokens") or 0)
                        cache_read = int(msg_usage.get("cache_read_input_tokens") or cache_read)
                        cache_written = int(msg_usage.get("cache_creation_input_tokens") or cache_written)
                    elif etype == "content_block_start":
                        block = data.get("content_block") or {}
                        if block.get("type") == "tool_use":
                            current_tool = {
                                "id": block.get("id", ""),
                                "name": block.get("name", ""),
                                "arguments": "",
                            }
                    elif etype == "content_block_delta":
                        delta = data.get("delta") or {}
                        dtype = delta.get("type")
                        # Output, of any kind (text, thinking, a tool call's
                        # arguments): timed for the reply's tokens per second.
                        carried = str(delta.get("text") or delta.get("thinking")
                                      or delta.get("partial_json") or "")
                        if carried:
                            generation.tick(len(carried), reasoning=dtype == "thinking_delta")
                        if dtype == "thinking_delta" and delta.get("thinking"):
                            # Extended thinking: its own blocks, never the answer.
                            yield StreamDelta(thinking=str(delta.get("thinking")))
                        if dtype == "text_delta":
                            piece = str(delta.get("text") or "")
                            if piece:
                                text_parts.append(piece)
                                shown = thinking.feed(piece)
                                thought = thinking.take_thinking()
                                if thought:
                                    yield StreamDelta(thinking=thought)
                                if shown:
                                    _emitted_any = True
                                    yield StreamDelta(content=shown)
                        elif dtype == "input_json_delta" and current_tool is not None:
                            current_tool["arguments"] += str(delta.get("partial_json") or "")
                    elif etype == "content_block_stop":
                        if current_tool is not None:
                            args_raw = current_tool.get("arguments") or "{}"
                            try:
                                args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                                if not isinstance(args, dict):
                                    args = {"_malformed": args}
                            except json.JSONDecodeError:
                                args = {"raw": args_raw}
                            tool_calls.append(
                                ToolCall(
                                    id=str(current_tool.get("id") or ""),
                                    name=str(current_tool.get("name") or ""),
                                    arguments=args,
                                )
                            )
                            current_tool = None
                    elif etype in ("message_delta", "message_stop"):
                        delta = data.get("delta") or {}
                        if delta.get("stop_reason"):
                            stop_reason = str(delta["stop_reason"])
                        usage = data.get("usage") or {}
                        if usage.get("input_tokens") is not None:
                            usage_in = int(usage.get("input_tokens") or 0)
                        if usage.get("output_tokens") is not None:
                            usage_out = int(usage.get("output_tokens") or usage_out)
                        if usage.get("cache_read_input_tokens") is not None:
                            cache_read = int(usage.get("cache_read_input_tokens") or 0)
                        if usage.get("cache_creation_input_tokens") is not None:
                            cache_written = int(usage.get("cache_creation_input_tokens") or 0)
        except LLMError:
            raise
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.ReadError,
            httpx.RemoteProtocolError,
        ) as exc:
            raise LLMError(
                f"Anthropic stream failed (network): {exc}",
                transient=True,
            ) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Anthropic] stream failed (%s) — falling back to chat()", exc)
            resp = await self.chat(
                messages, tools, max_tokens, temperature, model, response_format
            )
            # Only emit the full text when NOTHING was streamed yet;
            # re-yielding after partial deltas duplicated the prefix
            # (§29F duplicated-prefix invariant).
            if resp.content and not _emitted_any:
                yield StreamDelta(content=resp.content)
            yield StreamDelta(response=resp)
            return

        finish = {
            "end_turn": "stop",
            "tool_use": "tool_calls",
            "max_tokens": "length",
            "stop_sequence": "stop",
        }.get(stop_reason, stop_reason or ("tool_calls" if tool_calls else "stop"))
        usage_blob = {
            "input_tokens": usage_in,
            "output_tokens": usage_out,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_written,
        }
        cost, cost_known = self._anthropic_cost(payload["model"], usage_blob)
        shown = thinking.finish(cut=stop_reason == "max_tokens")
        for out in answer_deltas(shown, thinking.take_thinking()):
            yield out
        if thinking.retracted:
            yield StreamDelta(retract=thinking.retracted)
        content, hidden = split_reasoning("".join(text_parts), cut=stop_reason == "max_tokens")
        refused = refused_by_finish("Anthropic", stop_reason, content, tool_calls)
        if refused is not None:
            raise refused
        answered_usage = {**usage_blob, "total_tokens": usage_in + usage_out}
        generation_ms, generation_tokens = generation.timing(answered_usage)
        assembled = LLMResponse(
            content=content,
            reasoning_chars=len(hidden),
            tool_calls=tool_calls,
            finish_reason=finish,
            model=payload["model"],
            usage=answered_usage,
            cost_usd=cost,
            cost_known=cost_known,
            duration_ms=(time.monotonic() - start) * 1000,
            generation_ms=generation_ms,
            generation_tokens=generation_tokens,
        )
        yield StreamDelta(response=assembled)

    def _parse_response(
        self, data: dict[str, Any], model: str, start: float
    ) -> LLMResponse:
        """Map an Anthropic Messages response onto :class:`LLMResponse`."""
        text_parts: list[str] = []
        thought_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        stop_reason = data.get("stop_reason", "")
        for block in data.get("content", []):
            btype = block.get("type")
            if btype == "text":
                text_parts.append(block.get("text", ""))
            elif btype == "thinking" and block.get("thinking"):
                # Extended thinking: shown apart when asked, never the answer.
                thought_parts.append(str(block.get("thinking")).strip())
            elif btype == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=block.get("id", ""),
                        name=block.get("name", ""),
                        arguments=block.get("input") or {},
                    )
                )

        usage_raw = data.get("usage") or {}
        usage_in = usage_raw.get("input_tokens", 0)
        usage_out = usage_raw.get("output_tokens", 0)
        cache_read = int(usage_raw.get("cache_read_input_tokens") or 0)
        cache_written = int(usage_raw.get("cache_creation_input_tokens") or 0)
        # Map Anthropic stop_reason → OpenAI finish_reason.
        finish = {
            "end_turn": "stop",
            "tool_use": "tool_calls",
            "max_tokens": "length",
            "stop_sequence": "stop",
        }.get(stop_reason, stop_reason or "stop")

        usage_blob = {
            "input_tokens": usage_in,
            "output_tokens": usage_out,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_written,
        }
        cost, cost_known = self._anthropic_cost(model, usage_blob)

        content, hidden = split_reasoning("".join(text_parts), cut=stop_reason == "max_tokens")
        refused = refused_by_finish("Anthropic", stop_reason, content, tool_calls)
        if refused is not None:
            raise refused
        return LLMResponse(
            content=content,
            reasoning_chars=len(hidden),
            thinking="\n\n".join(t for t in (*thought_parts, hidden.strip()) if t),
            tool_calls=tool_calls,
            finish_reason=finish,
            model=model,
            usage={**usage_blob, "total_tokens": usage_in + usage_out},
            cost_usd=cost,
            cost_known=cost_known,
            duration_ms=(time.monotonic() - start) * 1000,
        )

    def _anthropic_cost(self, model: str, usage: dict[str, Any]) -> tuple[float, bool]:
        """(dollars, known): the configured price (the owner's), else this
        module's table for the model (kazma_core.model_prices.table_price),
        else unknown. An unlisted model was priced as Sonnet ($3 / $15)."""
        from kazma_core.model_prices import table_price

        inp, outp = self.config.input_cost_per_1m, self.config.output_cost_per_1m
        if inp is None or outp is None:
            found = table_price(_MODEL_COSTS, model)
            if found is None:
                return 0.0, False
            inp, outp = found
        return cost_from_usage(
            usage, input_cost_per_1m=inp, output_cost_per_1m=outp,
            cached_input_cost_per_1m=self.config.cached_input_cost_per_1m), True

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
