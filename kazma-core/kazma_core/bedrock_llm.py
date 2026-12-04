"""AWS Bedrock provider.

Bedrock is NOT OpenAI-compatible: requests are signed with AWS SigV4 and sent
to a region-scoped endpoint using model-specific APIs. This provider uses the
``Converse`` API (``/model/{id}/converse``) which gives a uniform interface
across Bedrock-hosted models (Anthropic Claude, Meta Llama, Mistral, etc.).

Credentials come from the standard boto3 chain (env vars, shared-credentials
file, IAM role). Requires ``boto3`` (``pip install boto3``); degrades with a
clear message when boto3 is missing.

Configuration keys (provider entry or env):
  * ``AWS_REGION`` / ``region`` — e.g. ``us-east-1``.
  * Standard boto3 creds: ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY``,
    ``AWS_SESSION_TOKEN``.
  * ``model`` — a Bedrock model id, e.g.
    ``anthropic.claude-3-5-sonnet-20241022-v2:0`` or ``meta.llama3-1-70b-instruct-v1:0``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from kazma_core.llm_provider import (
    LLMConfig,
    LLMError,
    LLMProvider,
    LLMResponse,
    ToolCall,
    own_key_answer,
    content_refusal,
    cost_from_usage,
    refused_by_finish,
    own_key_delta,
)
from kazma_core.llm_stream import GenerationClock, StreamDelta, answer_deltas
from kazma_core.reasoning_text import ThinkFilter, split_reasoning

logger = logging.getLogger(__name__)

# The Converse/ConverseStream APIs live on the bedrock-runtime (data-plane)
# client. The "bedrock" client is the control plane (ListFoundationModels,
# etc.) and has no converse method — using it made every chat call raise
# AttributeError (audit finding H-1).
_SERVICE = "bedrock-runtime"

# Approx cost per 1M tokens (USD) for common Bedrock models. Input/Output.
#: Converse's cache counts, by the Anthropic-shaped name Kazma's usage holds.
#: Beside ``inputTokens``, never inside it.
_CACHE_COUNTS = (
    ("cache_read_input_tokens", "cacheReadInputTokens"),
    ("cache_creation_input_tokens", "cacheWriteInputTokens"),
)

_MODEL_COSTS: dict[str, tuple[float, float]] = {
    "claude-3-5-sonnet": (3.0, 15.0),
    "claude-3-7-sonnet": (3.0, 15.0),
    "claude-3-haiku": (0.25, 1.25),
    "claude-3-opus": (15.0, 75.0),
    "llama3-1-70b": (0.99, 0.99),
    "llama3-1-8b": (0.22, 0.22),
}


class BedrockProvider(LLMProvider):
    """AWS Bedrock client via the Converse API (SigV4-signed via boto3)."""

    #: No reasoning switch: the Converse request carries none, so a call's
    #: level (``call_bounds``) leaves the model's own default.
    reasoning_switch = False

    def __init__(
        self,
        config: LLMConfig | None = None,
        *,
        region: str = "",
        aws_access_key_id: str = "",
        aws_secret_access_key: str = "",
        aws_session_token: str = "",
    ) -> None:
        super().__init__(config)
        # Settings' own values first (providers stage 2: the Bedrock form),
        # then the standard AWS chain (environment, shared files, an IAM role).
        self._region = (
            region.strip()
            or os.getenv("AWS_REGION", "")
            or os.getenv("AWS_DEFAULT_REGION", "")
            or "us-east-1"
        )
        self._credentials = {
            k: v.strip() for k, v in (
                ("aws_access_key_id", aws_access_key_id),
                ("aws_secret_access_key", aws_secret_access_key),
                ("aws_session_token", aws_session_token),
            ) if v and v.strip()
        }
        if len(self._credentials) == 1 and "aws_session_token" in self._credentials:
            self._credentials = {}  # a token alone is no credential
        self._client = None
        # A call made in a background bound's own clients, by its read bound.
        self._bounded: dict[float, Any] = {}
        logger.info("BedrockProvider initialized: model=%s region=%s",
                    self.config.model, self._region)

    def _get_client(self):
        """Lazily build a boto3 bedrock-runtime client. Returns None on error.

        boto3 sets its read timeout per client, not per request: a call made
        in a background bound (``call_bounds``, the recall fixes plan's B1)
        gets a client of its own whose read timeout is that bound, kept per
        bound. A person's call keeps the client it always had."""
        from kazma_core.call_bounds import CONNECT_S, current_bound

        bound = current_bound()
        if bound is not None and bound.timeout_s is None:
            bound = None  # a caller waits: the client it always had
        if bound is None and self._client is not None:
            return self._client
        if bound is not None and bound.timeout_s in self._bounded:
            return self._bounded[bound.timeout_s]
        try:
            import boto3  # type: ignore
        except ImportError:
            logger.error("[Bedrock] boto3 not installed. Run: pip install boto3")
            return None
        try:
            if bound is None:
                self._client = boto3.client(_SERVICE, region_name=self._region, **self._credentials)
                return self._client
            from botocore.config import Config  # type: ignore

            # The bound only lengthens a wait (a configured timeout longer than
            # it is kept), and one attempt: botocore retries a read timeout
            # by default, which would multiply the bound (the review of B1).
            client = boto3.client(
                _SERVICE, region_name=self._region,
                config=Config(read_timeout=max(float(bound.timeout_s), float(self.config.timeout)),
                              connect_timeout=CONNECT_S, retries={"total_max_attempts": 1, "mode": "standard"}),
                **self._credentials,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("[Bedrock] could not create boto3 client: %s", exc)
            return None
        self._bounded[bound.timeout_s] = client
        return client

    # ── Format translation (OpenAI → Bedrock Converse) ───────────────

    @staticmethod
    def _build_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Split into (system, messages) in Converse format.

        Bedrock Converse: system is a list of ``{text: ...}`` blocks at the
        top level; messages are ``{role, content: [{text|...}]}``.
        """
        system: list[dict[str, Any]] = []
        convo: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content")
            text = content if isinstance(content, str) else json.dumps(content)
            if role in ("system", "developer"):
                system.append({"text": text})
            elif role == "tool":
                # OpenAI tool result → Bedrock toolResult on the next user turn.
                convo.append({
                    "role": "user",
                    "content": [{"toolResult": {
                        "toolUseId": str(m.get("tool_call_id", "")),
                        "content": [{"text": text}],
                    }}],
                })
            elif role == "assistant" and m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if text:
                    blocks.append({"text": text})
                for tc in m["tool_calls"]:
                    fn = tc.get("function", {})
                    blocks.append({"toolUse": {
                        "toolUseId": tc.get("id", ""),
                        "name": fn.get("name", ""),
                        "input": fn.get("arguments") if isinstance(fn.get("arguments"), dict)
                        else _safe_json(fn.get("arguments", "{}")),
                    }})
                convo.append({"role": "assistant", "content": blocks})
            else:
                convo.append({"role": role, "content": [{"text": text}]})
        # Converse requires strict role alternation and ALL toolResults for a
        # turn's toolUses in ONE user message. The OpenAI loop emits one
        # role:"tool" dict per result (→ N consecutive user turns, often right
        # after a real user message) — coalesce the runs before sending.
        merged: list[dict[str, Any]] = []
        for msg in convo:
            if merged and merged[-1].get("role") == msg.get("role"):
                merged[-1]["content"] = list(merged[-1].get("content", [])) + list(
                    msg.get("content", [])
                )
                continue
            merged.append(msg)
        return system, merged

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in tools:
            fn = (t.get("function") or {}) if t.get("type") == "function" else t
            spec = fn.get("parameters") or {"type": "object", "properties": {}}
            out.append({
                "toolSpec": {
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "inputSchema": {"json": spec},
                }
            })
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
        import asyncio

        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            return own_key_answer(
                await BedrockProvider.chat(own, messages, tools, max_tokens, temperature, model, response_format))
        _ = response_format  # OpenAI-shaped; Bedrock Converse has no equivalent
        model_id = model or self.config.model
        system, convo = self._build_messages(messages)

        def _run() -> LLMResponse:
            client = self._get_client()
            if client is None:
                # boto3 not installed is a permanent configuration error, not a
                # model reply. Previously this returned a string as content,
                # making the failure indistinguishable from a normal response
                # (AGENTS.md §3). Raise so the supervisor retry/turn_failed /
                # friendly_llm_error machinery handles it.
                raise LLMError(
                    "Bedrock unavailable: boto3 is not installed",
                    transient=False,
                )
            start = time.monotonic()
            request = self._converse_request(
                model_id, system, convo, tools, max_tokens, temperature
            )
            try:
                resp = client.converse(**request)
            except Exception as exc:
                logger.error("[Bedrock] converse failed: %s", exc)
                # Classify boto3 ClientError via duck typing (avoid hard-importing
                # botocore, which is optional). 429 / 5xx / ThrottlingException
                # are transient; everything else is permanent — mirrors the
                # generic LLMProvider classification (AGENTS.md §3).
                transient = False
                kind = ""
                err_resp = getattr(exc, "response", None)
                if isinstance(err_resp, dict):
                    meta = err_resp.get("ResponseMetadata") or {}
                    status = meta.get("HTTPStatusCode")
                    code = str((err_resp.get("Error") or {}).get("Code", ""))
                    err_msg = str((err_resp.get("Error") or {}).get("Message", ""))
                    if status == 429 or (status and status >= 500) or "Throttling" in code:
                        transient = True
                    if status == 429 or "Throttling" in code:
                        kind = "rate_limit_exhausted"
                    # Context overflow must carry kind="context_overflow" so
                    # the watchdog routes to compaction instead of failing the
                    # turn (mirrors the generic provider).
                    refused = content_refusal("Bedrock", 400, {"message": err_msg}) if code == "ValidationException" else None
                    if refused is not None:
                        raise refused from exc
                    _err_l = (code + " " + err_msg).lower()
                    if any(
                        marker in _err_l
                        for marker in (
                            "context_length_exceeded",
                            "input is too long",
                            "prompt is too long",
                            "exceeds the context",
                            "context window",
                            "too many tokens",
                            "context length",
                        )
                    ):
                        kind = "context_overflow"
                raise LLMError(
                    f"Bedrock converse failed: {exc}",
                    transient=transient,
                    kind=kind,
                ) from exc
            return self._parse(resp, model_id, start)

        return await asyncio.to_thread(_run)

    def _converse_request(
        self,
        model_id: str,
        system: list[dict[str, Any]],
        convo: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int | None,
        temperature: float | None,
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "modelId": model_id,
            "messages": convo,
            "inferenceConfig": {
                "maxTokens": max_tokens or self.config.max_tokens,
                "temperature": temperature if temperature is not None else self.config.temperature,
            },
        }
        if system:
            request["system"] = system
        if tools:
            request["toolConfig"] = {"tools": self._convert_tools(tools)}
        return request

    def _parse(self, resp: dict[str, Any], model_id: str, start: float) -> LLMResponse:
        """Map a Converse response onto :class:`LLMResponse`."""
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        thought_parts: list[str] = []
        output = (resp.get("output") or {}).get("message") or {}
        for block in output.get("content", []):
            if "text" in block:
                text_parts.append(block["text"])
            elif "reasoningContent" in block:
                # A reasoning model's thinking: shown apart when asked, never
                # the answer (a redacted one carries no text).
                said = ((block.get("reasoningContent") or {}).get("reasoningText") or {}).get("text")
                if said:
                    thought_parts.append(str(said).strip())
            elif "toolUse" in block:
                tu = block["toolUse"]
                tool_calls.append(ToolCall(
                    id=tu.get("toolUseId", ""),
                    name=tu.get("name", ""),
                    arguments=tu.get("input") or {},
                ))

        stop_reason = resp.get("stopReason", "")
        finish = {
            "end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length",
            "tool_use": "tool_calls", "finish": "stop",
        }.get(stop_reason, stop_reason or "stop")

        usage = resp.get("usage") or {}
        usage_in = usage.get("inputTokens", 0)
        usage_out = usage.get("outputTokens", 0)
        usage_blob = {"input_tokens": usage_in, "output_tokens": usage_out}
        for ours, theirs in _CACHE_COUNTS:
            if usage.get(theirs):
                usage_blob[ours] = int(usage[theirs])
        # The configured price (the owner's), else this module's table
        # (kazma_core.model_prices.table_price), else unknown: an unlisted
        # model was priced as Sonnet ($3 / $15).
        from kazma_core.model_prices import table_price

        in_cost, out_cost = self.config.input_cost_per_1m, self.config.output_cost_per_1m
        if in_cost is None or out_cost is None:
            in_cost, out_cost = table_price(_MODEL_COSTS, model_id) or (None, None)
        cost_known = in_cost is not None and out_cost is not None
        cost = cost_from_usage(
            usage_blob, input_cost_per_1m=in_cost, output_cost_per_1m=out_cost,
            cached_input_cost_per_1m=self.config.cached_input_cost_per_1m) if cost_known else 0.0

        content, hidden = split_reasoning("".join(text_parts), cut=stop_reason == "max_tokens")
        refused = refused_by_finish("Bedrock", stop_reason, content, tool_calls)
        if refused is not None:
            raise refused
        return LLMResponse(
            content=content,
            reasoning_chars=len(hidden),
            thinking="\n\n".join(t for t in (*thought_parts, hidden.strip()) if t),
            tool_calls=tool_calls,
            finish_reason=finish,
            model=model_id,
            usage={**usage_blob, "total_tokens": usage_in + usage_out},
            cost_usd=cost,
            cost_known=cost_known,
            duration_ms=(time.monotonic() - start) * 1000,
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> Any:
        """Bedrock ConverseStream — token deltas, then a final LLMResponse.

        Must override the parent OpenAI SSE path: Bedrock is SigV4, not
        ``/chat/completions``. Falls back to one-chunk ``chat()`` if the
        stream API is unavailable.
        """
        import asyncio

        own = await self._person_call(model)
        if own is not None:
            # Their own key (Spaces S2-04): the whole call is theirs.
            async for delta in BedrockProvider.chat_stream(
                own, messages, tools, max_tokens, temperature, model, response_format,
            ):
                yield own_key_delta(delta)
            return
        _ = response_format
        model_id = model or self.config.model
        system, convo = self._build_messages(messages)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue()

        def _run() -> None:
            client = self._get_client()
            if client is None:
                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    LLMError("Bedrock unavailable: boto3 is not installed", transient=False),
                )
                loop.call_soon_threadsafe(queue.put_nowait, None)
                return
            start = time.monotonic()
            request = self._converse_request(
                model_id, system, convo, tools, max_tokens, temperature
            )
            try:
                stream_fn = getattr(client, "converse_stream", None)
                if stream_fn is None:
                    raise RuntimeError("converse_stream unavailable")
                resp = stream_fn(**request)
            except Exception as exc:  # noqa: BLE001
                loop.call_soon_threadsafe(queue.put_nowait, exc)
                loop.call_soon_threadsafe(queue.put_nowait, None)
                return
            text_parts: list[str] = []
            thinking = ThinkFilter()
            generation = GenerationClock()  # first to last output chunk
            tool_calls: list[ToolCall] = []
            usage_in = 0
            usage_out = 0
            usage_cache: dict[str, int] = {}
            stop_reason = ""
            current_tool: dict[str, Any] | None = None
            try:
                for event in resp.get("stream") or []:
                    if not isinstance(event, dict):
                        continue
                    start_blk = (event.get("contentBlockStart") or {}).get("start") or {}
                    if "toolUse" in start_blk:
                        tu = start_blk["toolUse"] or {}
                        current_tool = {
                            "id": tu.get("toolUseId", ""),
                            "name": tu.get("name", ""),
                            "input": "",
                        }
                    delta = (event.get("contentBlockDelta") or {}).get("delta") or {}
                    if delta:  # output of any kind: timed for tokens per second
                        _tick_output(generation, delta)
                    # Reasoning content and a think block in the text are the
                    # thinking text, apart from the answer.
                    thought, shown = _reasoning_of(delta), ""
                    if "text" in delta:
                        chunk = str(delta.get("text") or "")
                        if chunk:
                            text_parts.append(chunk)
                            shown = thinking.feed(chunk)
                            thought += thinking.take_thinking()
                    for out in answer_deltas(shown, thought):
                        loop.call_soon_threadsafe(queue.put_nowait, out)
                    if "toolUse" in delta and current_tool is not None:
                        current_tool["input"] += str(
                            (delta.get("toolUse") or {}).get("input") or ""
                        )
                    if "contentBlockStop" in event and current_tool is not None:
                        raw_in = current_tool.get("input") or "{}"
                        parsed = _safe_json(raw_in) if isinstance(raw_in, str) else (raw_in or {})
                        tool_calls.append(ToolCall(
                            id=str(current_tool.get("id") or ""),
                            name=str(current_tool.get("name") or ""),
                            arguments=parsed if isinstance(parsed, dict) else {},
                        ))
                        current_tool = None
                    if "messageStop" in event:
                        stop_reason = str(
                            (event.get("messageStop") or {}).get("stopReason") or ""
                        )
                    meta = event.get("metadata") or {}
                    usage = meta.get("usage") or {}
                    if usage:
                        usage_in = int(usage.get("inputTokens") or usage_in or 0)
                        usage_out = int(usage.get("outputTokens") or usage_out or 0)
                        usage_cache.update({t: int(usage[t]) for _o, t in _CACHE_COUNTS if usage.get(t)})
            except Exception as exc:  # noqa: BLE001
                loop.call_soon_threadsafe(queue.put_nowait, exc)
                loop.call_soon_threadsafe(queue.put_nowait, None)
                return
            shown = thinking.finish(cut=stop_reason == "max_tokens")
            for out in answer_deltas(shown, thinking.take_thinking()):
                loop.call_soon_threadsafe(queue.put_nowait, out)
            if thinking.retracted:
                loop.call_soon_threadsafe(queue.put_nowait, StreamDelta(retract=thinking.retracted))
            fake = {
                "output": {
                    "message": {
                        "content": (
                            ([{"text": "".join(text_parts)}] if text_parts else [])
                            + [
                                {
                                    "toolUse": {
                                        "toolUseId": tc.id,
                                        "name": tc.name,
                                        "input": tc.arguments,
                                    }
                                }
                                for tc in tool_calls
                            ]
                        )
                    }
                },
                "stopReason": stop_reason,
                "usage": {"inputTokens": usage_in, "outputTokens": usage_out, **usage_cache},
            }
            parsed_resp = self._parse(fake, model_id, start)
            parsed_resp.generation_ms, parsed_resp.generation_tokens = generation.timing(parsed_resp.usage)
            loop.call_soon_threadsafe(
                queue.put_nowait, StreamDelta(response=parsed_resp)
            )
            loop.call_soon_threadsafe(queue.put_nowait, None)

        worker = asyncio.create_task(asyncio.to_thread(_run))
        emitted_any = False
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    # Stream API missing / failed — one-chunk fallback.
                    logger.warning("[Bedrock] converse_stream failed: %s", item)
                    resp = await self.chat(
                        messages, tools, max_tokens, temperature, model, response_format
                    )
                    if resp.content and not emitted_any:
                        yield StreamDelta(content=resp.content)
                    yield StreamDelta(response=resp)
                    return
                if isinstance(item, StreamDelta) and item.content:
                    emitted_any = True
                yield item
        finally:
            # Bounded (FA-137's gate): an unbounded await on the stream worker
            # after cancelling it.
            from kazma_core.bounded_cancel import cancel_and_wait

            await cancel_and_wait(worker, what="the Bedrock stream worker", timeout=5.0)

    async def close(self) -> None:
        # boto3 clients hold no asyncio resources.
        self._client = None
        self._bounded = {}


def _reasoning_of(delta: dict[str, Any]) -> str:
    """The reasoning text a Converse stream delta carries ("" for none, and
    for a signature or redacted reasoning)."""
    return str((delta.get("reasoningContent") or {}).get("text") or "")


def _tick_output(clock: GenerationClock, delta: dict[str, Any]) -> None:
    """Tick *clock* with the output a Converse stream delta carries (text,
    a tool call's input, reasoning); a delta carrying none (a signature) is
    not output."""
    tool_input = (delta.get("toolUse") or {}).get("input")
    reasoned = str((delta.get("reasoningContent") or {}).get("text") or "")
    carried = len(str(delta.get("text") or "")) + len(str(tool_input or "")) + len(reasoned)
    if carried:
        clock.tick(carried, reasoning=bool(reasoned))


def _safe_json(s: str) -> dict[str, Any]:
    try:
        return json.loads(s) if isinstance(s, str) else (s or {})
    except Exception:  # noqa: BLE001
        return {}
