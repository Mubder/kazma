"""The model's thinking text is captured from every provider's shape, apart
from the answer, and the answer is the same as before (the owner's request
of 2026-11-25; ``kazma_core/agent/show_thinking.py``).

Each recorded stream goes through the real client class (an httpx mock
transport, or a stub boto3 client for Bedrock): the thinking text it yields
as ``StreamDelta.thinking`` is the model's, and what it yields as answer
tokens, and the final response's ``content``, are byte for byte what the
code before this change gave for the same stream (``BEFORE``, recorded by
running :func:`run_stream` on the parent commit, 0f8e041db). A blocking
answer carries the same text as ``LLMResponse.thinking``.

``invoke_llm_chat`` sends it to the consumer as ``on_chat_model_thinking``
only when the consumer asked for it (``register_delta_queue(...,
thinking=True)``: the web chat with ``agent.show_thinking`` on); asked for
nothing -- the negative control -- no thinking event is sent and the tokens
are the same. The web chat's streamer sends it as the ``thinking`` frame and
keeps it as the turn's ``thinking`` part, and sends and keeps none with the
setting off.

Gemini: Kazma asks Vertex / AI Studio for no thoughts (no
``include_thoughts``), so the client gets none; Gemini through a router that
sends a ``reasoning`` field is the OpenRouter shape below.

No network, no real provider, no install's data.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from tests._ledger_here import ledger_store_in

ANSWER = "The meeting is on Thursday at ten, in the small room."
WORDS = [{"content": w + " "} for w in ANSWER.split()]

#: Recorded OpenAI-compatible stream shapes (``choices[0].delta``).
OPENAI_STREAMS: dict[str, list[dict[str, Any]]] = {
    # DeepSeek, Qwen on Model Studio: a reasoning field before the answer.
    "deepseek reasoning_content": [
        {"role": "assistant", "content": ""},
        {"reasoning_content": "The user asks "}, {"reasoning_content": "when the meeting is."},
        *WORDS,
    ],
    # OpenRouter (and Gemini behind it): ``reasoning``.
    "openrouter reasoning": [{"reasoning": "Checking the calendar."}, *WORDS],
    # Mistral's reasoning models: thinking parts in the content list.
    "mistral thinking parts": [
        {"content": [{"type": "thinking", "thinking": [{"type": "text", "text": "Look it up."}]}]},
        *WORDS,
    ],
    # vLLM / llama.cpp / Ollama with no reasoning parser: a think block,
    # its tags cut across chunks.
    "think tags in the content": [
        {"content": "<think>"}, {"content": "\nLet me look"}, {"content": " it up.\n</th"},
        {"content": "ink>\n\n"}, *WORDS,
    ],
    # Qwen, 2026-11-22: a reasoning field, the answer, a stray closing tag,
    # and the answer again.
    "qwen stray closing tag": [
        {"reasoning_content": "The user asks when."}, *WORDS, {"content": "</think>"}, {"content": "\n\n"},
        *WORDS,
    ],
    # Arabic thinking in a think block.
    "arabic think block": [
        {"content": "<think>\n"}, {"content": "أبحث عن الموعد."}, {"content": "\n</think>\n"},
        {"content": "الاجتماع يوم الخميس"},
    ],
    "no thinking": list(WORDS),
    # The review of 50c37272d (M1): the answer twice around a stray tag, and
    # no reasoning field. It is no thinking at all, streamed or not.
    "answer twice, no reasoning field": [*WORDS, {"content": "</think>"}, {"content": "\n\n"}, *WORDS],
}

#: The thinking text each stream must give.
THINKING = {
    "deepseek reasoning_content": "The user asks when the meeting is.",
    "openrouter reasoning": "Checking the calendar.",
    "mistral thinking parts": "Look it up.",
    "think tags in the content": "Let me look it up.",
    # What came before the stray tag was the answer said twice: not thinking.
    "qwen stray closing tag": "The user asks when.",
    "arabic think block": "أبحث عن الموعد.",
    "no thinking": "",
    "answer twice, no reasoning field": "",
}

_TRAIL = " ".join(ANSWER.split()) + " "

#: What the code before this change gave for each stream: (the answer
#: tokens it streamed, the final response's content). Recorded on 0f8e041db
#: with :func:`run_stream`.
BEFORE: dict[str, tuple[str, str]] = {
    "deepseek reasoning_content": (_TRAIL, _TRAIL),
    "openrouter reasoning": (_TRAIL, _TRAIL),
    "mistral thinking parts": (_TRAIL, _TRAIL),
    "think tags in the content": (_TRAIL, _TRAIL),
    "qwen stray closing tag": (_TRAIL, _TRAIL),
    "arabic think block": ("الاجتماع يوم الخميس", "الاجتماع يوم الخميس"),
    "no thinking": (_TRAIL, _TRAIL),
    "answer twice, no reasoning field": (_TRAIL, _TRAIL),
    "anthropic thinking blocks": ("The meeting is on Thursday.", "The meeting is on Thursday."),
    "bedrock reasoning content": ("The meeting is on Thursday.", "The meeting is on Thursday."),
}


def _sse(pieces: list[dict[str, Any]]) -> str:
    frames = [json.dumps({"choices": [{"index": 0, "delta": d}]}) for d in pieces]
    frames.append(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
    return "".join(f"data: {f}\n\n" for f in frames) + "data: [DONE]\n\n"


def _openai_client(body: str):
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    client = LLMProvider(LLMConfig(base_url="https://api.example.com/v1", api_key="k", model="m"))
    wired = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})),
        base_url="https://api.example.com/v1")

    async def _wired():
        return wired

    client._get_client = _wired
    return client


#: Anthropic's Messages stream with extended thinking (its SSE, as sent).
ANTHROPIC_EVENTS: list[dict[str, Any]] = [
    {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "The user "}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "asks when."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "c2ln"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "The meeting "}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "is on Thursday."}},
    {"type": "content_block_stop", "index": 1},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 20}},
    {"type": "message_stop"},
]

#: Bedrock ConverseStream with reasoning content (the boto3 event shapes).
BEDROCK_EVENTS: list[dict[str, Any]] = [
    {"messageStart": {"role": "assistant"}},
    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "The user "}}}},
    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "asks when."}}}},
    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"reasoningContent": {"signature": "c2ln"}}}},
    {"contentBlockStop": {"contentBlockIndex": 0}},
    {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": "The meeting "}}},
    {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": "is on Thursday."}}},
    {"contentBlockStop": {"contentBlockIndex": 1}},
    {"messageStop": {"stopReason": "end_turn"}},
    {"metadata": {"usage": {"inputTokens": 12, "outputTokens": 20}}},
]


def _anthropic_client():
    from kazma_core.anthropic_llm import AnthropicProvider
    from kazma_core.llm_provider import LLMConfig

    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ANTHROPIC_EVENTS)
    client = AnthropicProvider(LLMConfig(api_key="k", model="claude-x"))
    wired = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})),
        base_url="https://api.anthropic.example/v1")

    async def _wired():
        return wired

    client._get_client = _wired
    return client


def _bedrock_client():
    from kazma_core.bedrock_llm import BedrockProvider
    from kazma_core.llm_provider import LLMConfig

    class _Boto:
        def converse_stream(self, **request):
            return {"stream": list(BEDROCK_EVENTS)}

    client = BedrockProvider(LLMConfig(model="m"), region="us-east-1")
    client._get_client = lambda: _Boto()
    return client


THINKING["anthropic thinking blocks"] = "The user asks when."
THINKING["bedrock reasoning content"] = "The user asks when."


def client_for(name: str):
    if name == "anthropic thinking blocks":
        return _anthropic_client()
    if name == "bedrock reasoning content":
        return _bedrock_client()
    return _openai_client(_sse(OPENAI_STREAMS[name]))


async def run_stream(name: str) -> tuple[str, str, str]:
    """``(answer tokens, final content, thinking text)`` of one recorded
    stream through its real client class."""
    shown, thought, final = "", "", None
    async for delta in client_for(name).chat_stream([{"role": "user", "content": "when?"}]):
        shown += delta.content or ""
        thought += getattr(delta, "thinking", "") or ""
        if getattr(delta, "retract", ""):
            shown = shown.removesuffix(delta.retract)
        final = delta.response or final
    assert final is not None
    return shown, final.content, thought


ALL = [*OPENAI_STREAMS, "anthropic thinking blocks", "bedrock reasoning content"]


@pytest.fixture(autouse=True)
def _streaming(monkeypatch):
    monkeypatch.setenv("KAZMA_LLM_STREAM", "1")


@pytest.mark.parametrize("name", ALL)
async def test_the_thinking_is_captured_and_the_answer_is_unchanged(name):
    shown, content, thought = await run_stream(name)
    assert (shown, content) == BEFORE[name], "the answer is not what it was before"
    assert thought.strip() == THINKING[name].strip()
    assert "Thursday" not in thought and "الخميس" not in thought, "the answer leaked into the thinking"
    assert "<think" not in thought and "</think" not in thought


def test_every_recorded_shape_has_its_answer_recorded():
    assert set(ALL) == set(BEFORE) == set(THINKING)


# ── a blocking answer: LLMResponse.thinking ─────────────────────────────


@pytest.mark.parametrize(("message", "thought"), [
    ({"content": "<think>\nhm, Thursday?</think>" + ANSWER}, "hm, Thursday?"),
    ({"content": ANSWER, "reasoning_content": "hm"}, "hm"),
    ({"content": ANSWER, "reasoning": "hm"}, "hm"),
    ({"content": [{"type": "thinking", "thinking": [{"type": "text", "text": "hm"}]},
                  {"type": "text", "text": ANSWER}]}, "hm"),
    ({"content": ANSWER}, ""),
    # The answer twice around a stray tag is no thinking (M1).
    ({"content": ANSWER + "</think>\n\n" + ANSWER}, ""),
])
async def test_a_blocking_answer_carries_its_thinking_apart(message, thought):
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    client = LLMProvider(LLMConfig(base_url="https://api.example.com/v1", api_key="k", model="m"))
    wired = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}], "usage": {}})),
        base_url="https://api.example.com/v1")

    async def _wired():
        return wired

    client._get_client = _wired
    answer = await client.chat([{"role": "user", "content": "when?"}])
    assert answer.content == ANSWER
    assert answer.thinking == thought


def test_anthropic_and_bedrock_blocking_answers_carry_their_thinking():
    from kazma_core.anthropic_llm import AnthropicProvider
    from kazma_core.bedrock_llm import BedrockProvider
    from kazma_core.llm_provider import LLMConfig

    anthropic = AnthropicProvider(LLMConfig(api_key="k", model="claude-x"))
    got = anthropic._parse_response({"content": [
        {"type": "thinking", "thinking": "The user asks when.", "signature": "c2ln"},
        {"type": "redacted_thinking", "data": "xx"},
        {"type": "text", "text": ANSWER}], "usage": {}}, "claude-x", 0.0)
    assert (got.content, got.thinking) == (ANSWER, "The user asks when.")
    bedrock = BedrockProvider(LLMConfig(model="m"), region="us-east-1")
    got = bedrock._parse({"output": {"message": {"content": [
        {"reasoningContent": {"reasoningText": {"text": "The user asks when.", "signature": "c2ln"}}},
        {"reasoningContent": {"redactedContent": b"xx"}},
        {"text": ANSWER}]}}, "stopReason": "end_turn"}, "m", 0.0)
    assert (got.content, got.thinking) == (ANSWER, "The user asks when.")


# ── invoke_llm_chat: sent only to a consumer that asked ────────────────


async def _through_invoke(name: str, *, wants: bool) -> tuple[list[str], list[str], str]:
    from kazma_core.llm_stream import invoke_llm_chat, register_delta_queue, unregister_delta_queue

    _THOUGHTS.pop("th-think", None)
    queue: asyncio.Queue = asyncio.Queue()
    register_delta_queue("th-think", queue, thinking=wants)
    try:
        response = await invoke_llm_chat(
            client_for(name), [{"role": "user", "content": "when?"}])
        tokens = [e["data"]["chunk"]["content"] for e in _drain(queue) if e["event"] == "on_chat_model_stream"]
    finally:
        unregister_delta_queue("th-think")
    return tokens, _THOUGHTS.pop("th-think", []), response.content


_THOUGHTS: dict[str, list[str]] = {}


def _drain(queue: asyncio.Queue) -> list[dict[str, Any]]:
    out = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("event") == "on_chat_model_thinking":
            _THOUGHTS.setdefault("th-think", []).append(event["data"]["text"])
        out.append(event)
    return out


@pytest.fixture
def _thread():
    from kazma_core.safety.hitl import reset_current_thread_id, set_current_thread_id

    _THOUGHTS.pop("th-think", None)
    token = set_current_thread_id("th-think")
    yield
    reset_current_thread_id(token)


@pytest.mark.parametrize("name", ["deepseek reasoning_content", "think tags in the content",
                                  "anthropic thinking blocks", "bedrock reasoning content"])
async def test_the_thinking_reaches_a_consumer_that_asked(name, _thread):
    tokens, thoughts, content = await _through_invoke(name, wants=True)
    assert "".join(thoughts).strip() == THINKING[name]
    assert "".join(tokens) == BEFORE[name][0] and content == BEFORE[name][1]


@pytest.mark.parametrize("name", ["deepseek reasoning_content", "think tags in the content",
                                  "anthropic thinking blocks", "bedrock reasoning content"])
async def test_negative_control_a_consumer_that_did_not_ask_gets_no_thinking(name, _thread):
    tokens, thoughts, content = await _through_invoke(name, wants=False)
    assert thoughts == []
    assert "".join(tokens) == BEFORE[name][0] and content == BEFORE[name][1]


async def test_a_blocking_call_sends_its_thinking_once(_thread, monkeypatch):
    """The stream switched off (``KAZMA_LLM_STREAM=0``): the answer's
    ``thinking`` is sent once, after the call."""
    monkeypatch.setenv("KAZMA_LLM_STREAM", "0")
    from kazma_core.llm_provider import LLMConfig, LLMProvider
    from kazma_core.llm_stream import invoke_llm_chat, register_delta_queue, unregister_delta_queue

    client = LLMProvider(LLMConfig(base_url="https://api.example.com/v1", api_key="k", model="m"))
    wired = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": ANSWER, "reasoning_content": "hm"},
                     "finish_reason": "stop"}], "usage": {}})), base_url="https://api.example.com/v1")

    async def _wired():
        return wired

    client._get_client = _wired
    queue: asyncio.Queue = asyncio.Queue()
    register_delta_queue("th-think", queue, thinking=True)
    try:
        answer = await invoke_llm_chat(client, [{"role": "user", "content": "when?"}])
    finally:
        unregister_delta_queue("th-think")
    events = _drain(queue)
    assert answer.content == ANSWER
    assert [e["data"]["text"] for e in events if e["event"] == "on_chat_model_thinking"] == ["hm"]


# ── the setting ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("stored", "shown"), [
    (None, False), (False, False), (True, True), ("true", True), ("off", False), ("maybe", False),
])
def test_the_setting_reads_on_or_off(monkeypatch, stored, shown):
    from kazma_core.agent import show_thinking as mod

    class _Store:
        def get(self, key, default=None):
            assert key == mod.SHOW_THINKING_KEY
            return default if stored is None else stored

    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Store())
    assert mod.show_thinking() is shown


def test_the_setting_is_validated():
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert validate_setting("agent.show_thinking", "true")[0] is True
    assert validate_setting("agent.show_thinking", False)[0] is False
    with pytest.raises(SettingRejected):
        validate_setting("agent.show_thinking", "sometimes")


# ── the web chat's streamer: the frame and the stored part ─────────────


def _frames_of(frames: list[str], event: str) -> list[dict[str, Any]]:
    out = []
    for frame in frames:
        body = frame.lstrip("id: 0123456789\n")
        if body.startswith(f"event: {event}\n"):
            out.append(json.loads(body.split("data: ", 1)[1].split("\n\n", 1)[0]))
    return out


def _turn(tmp_path, monkeypatch, *, shown: bool, name: str = "deepseek reasoning_content",
          calls: tuple[str, ...] = (), crash: bool = False):
    """One web turn through the real streamer whose model call streams the
    recorded *name* (or each of *calls*, a tool run between two); *crash*:
    the graph fails after them. ``(frames, stored assistant row)``."""
    monkeypatch.setattr("kazma_core.paths.data_dir", lambda *, create=True: tmp_path)
    ledger_store_in(tmp_path, monkeypatch)
    monkeypatch.setattr("kazma_core.agent.show_thinking.show_thinking", lambda: shown)
    from kazma_core.llm_stream import invoke_llm_chat
    from kazma_core.observability import llm_ledger
    from kazma_ui.session_manager import get_session_manager, reset_session_manager
    from kazma_ui.sse_chat import _stream_langgraph_events

    monkeypatch.setattr(llm_ledger, "_conn", None)
    llm_ledger._get_conn(str(tmp_path / "llm_calls.db"))
    reset_session_manager()
    turn = f"turn-think-{int(shown)}"
    asked = datetime.now(UTC) - timedelta(seconds=5)
    sess = get_session_manager().get_or_create(f"sess-{turn}")
    sess.messages = [
        {"role": "user", "content": "when?", "ts": asked.isoformat()},
        {"role": "assistant", "turn_id": turn, "ts": asked.isoformat(), "content": ""},
    ]

    # What the graph's checkpoint holds, as a real graph keeps it: this
    # turn's question, then the answer the model gave. The turn has two
    # writers -- the streamer's terminal write and the detached persist
    # (``_persist_detached_reply`` -> ``close_turn``) -- and both read the
    # answer from here. A bare MagicMock cannot be awaited, so close_turn
    # read none and, when the pump ended before the stream drained (Linux,
    # 2026-12-04), wrote "finished without producing a reply" over the answer.
    checkpoint: list[dict[str, str]] = [{"role": "user", "content": "when?"}]

    async def _segment(*args, **kwargs):
        from kazma_core.llm_stream import emit_tool_activity

        for i, call in enumerate(calls or (name,)):
            if i:
                emit_tool_activity("start", "web_search", call_id=f"c{i}", inputs={"q": "when"})
                emit_tool_activity("end", "web_search", call_id=f"c{i}", result="Thursday")
            response = await invoke_llm_chat(client_for(call), [{"role": "user", "content": "when?"}])
            checkpoint.append({"role": "assistant", "content": response.content})
        if crash:
            raise RuntimeError("the graph failed")
        yield {
            "event": "on_chain_end",
            "data": {"output": {"messages": [{"role": "assistant", "content": response.content}]}},
            "name": "__end__",
        }

    graph = MagicMock()
    graph.astream_events.side_effect = _segment
    graph.aget_state = AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(
        values={"messages": list(checkpoint)}, next=(), tasks=()))

    async def _collect():
        return [f async for f in _stream_langgraph_events(
            graph, {"messages": []}, {"configurable": {"thread_id": f"th-{turn}"}},
            thread_id=f"th-{turn}", session_id=f"sess-{turn}", reply_turn_id=turn,
        )]

    try:
        frames = asyncio.run(_collect())
    finally:
        conn = llm_ledger._conn
        if conn is not None:
            conn.close()
        monkeypatch.setattr(llm_ledger, "_conn", None)
    row = next(m for m in get_session_manager().get(f"sess-{turn}").messages
               if m.get("role") == "assistant" and m.get("turn_id") == turn)
    return frames, row


def test_the_web_turn_sends_and_keeps_the_thinking(tmp_path, monkeypatch):
    frames, row = _turn(tmp_path, monkeypatch, shown=True)
    thinking = _frames_of(frames, "thinking")
    assert "".join(f["content"] for f in thinking) == THINKING["deepseek reasoning_content"]
    assert len({f["segment"] for f in thinking}) == 1 and all(f.get("seq") for f in thinking)
    tokens = "".join(f["content"] for f in _frames_of(frames, "token"))
    assert "asks" not in tokens and "Thursday" in tokens
    from kazma_ui.turn_document import _thinking_of as thinking_of
    from kazma_ui.turn_document import text_of

    parts = row.get("parts") or []
    assert thinking_of(parts) == THINKING["deepseek reasoning_content"]
    assert "asks" not in (row.get("content") or "") and "asks" not in text_of(parts)
    assert not any(a.get("detail") == THINKING["deepseek reasoning_content"] for a in row.get("activity") or [])


def test_negative_control_the_setting_off_sends_and_keeps_nothing(tmp_path, monkeypatch):
    frames, row = _turn(tmp_path, monkeypatch, shown=False)
    assert _frames_of(frames, "thinking") == []
    assert not [p for p in row.get("parts") or [] if p.get("type") == "thinking"]
    on_frames, on_row = _turn(tmp_path / "on", monkeypatch, shown=True)
    tokens = "".join(f["content"] for f in _frames_of(frames, "token"))
    assert tokens == "".join(f["content"] for f in _frames_of(on_frames, "token")), \
        "the answer differs with the setting"
    assert (row.get("content") or "") == (on_row.get("content") or "")


def test_a_turn_whose_model_sent_no_thinking_keeps_none(tmp_path, monkeypatch):
    frames, row = _turn(tmp_path, monkeypatch, shown=True, name="no thinking")
    assert _frames_of(frames, "thinking") == []
    assert not [p for p in row.get("parts") or [] if p.get("type") == "thinking"]


# ── the review of 50c37272d ─────────────────────────────────────────────


async def test_the_answer_twice_is_never_thinking_streamed_or_not(_thread, monkeypatch):
    """M1: a Qwen-style reply with no reasoning field sending the answer, a
    stray closing tag and the answer again sends no thinking, streamed or
    blocking; the parsers share one rule (``reasoning_text.thinking_text``)."""
    name = "answer twice, no reasoning field"
    tokens, thoughts, content = await _through_invoke(name, wants=True)
    assert thoughts == [] and content.strip() == ANSWER
    monkeypatch.setenv("KAZMA_LLM_STREAM", "0")
    from kazma_core.llm_stream import invoke_llm_chat, register_delta_queue, unregister_delta_queue

    client = _openai_client("")
    wired = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": ANSWER + "</think>\n\n" + ANSWER},
                     "finish_reason": "stop"}], "usage": {}})), base_url="https://api.example.com/v1")

    async def _wired():
        return wired

    client._get_client = _wired
    queue: asyncio.Queue = asyncio.Queue()
    register_delta_queue("th-think", queue, thinking=True)
    try:
        answer = await invoke_llm_chat(client, [{"role": "user", "content": "when?"}])
    finally:
        unregister_delta_queue("th-think")
    assert answer.content == ANSWER and answer.thinking == ""
    assert [e for e in _drain(queue) if e["event"] == "on_chat_model_thinking"] == []


def test_the_answer_twice_in_anthropic_and_bedrock_parsers():
    from kazma_core.anthropic_llm import AnthropicProvider
    from kazma_core.bedrock_llm import BedrockProvider
    from kazma_core.llm_provider import LLMConfig

    twice = ANSWER + "</think>" + ANSWER
    got = AnthropicProvider(LLMConfig(api_key="k", model="claude-x"))._parse_response(
        {"content": [{"type": "text", "text": twice}], "usage": {}}, "claude-x", 0.0)
    assert (got.content, got.thinking) == (ANSWER, "")
    got = BedrockProvider(LLMConfig(model="m"), region="us-east-1")._parse(
        {"output": {"message": {"content": [{"text": twice}]}}, "stopReason": "end_turn"}, "m", 0.0)
    assert (got.content, got.thinking) == (ANSWER, "")


def test_the_thinking_rule_keeps_real_thinking():
    """Negative control for M1: thinking that is not the answer is kept."""
    from kazma_core.reasoning_text import thinking_text

    assert thinking_text(["The user asks when."], "", ANSWER) == "The user asks when."
    assert thinking_text([], "First I add them.", ANSWER) == "First I add them."
    assert thinking_text(["a", ""], ANSWER, ANSWER) == "a"


def test_two_model_calls_think_in_two_paragraphs(tmp_path, monkeypatch):
    """M2: a tool between two model calls: their thinking is two paragraphs,
    on the page and in the stored turn."""
    frames, row = _turn(tmp_path, monkeypatch, shown=True,
                        calls=("deepseek reasoning_content", "openrouter reasoning"))
    sent = "".join(f["content"] for f in _frames_of(frames, "thinking"))
    want = THINKING["deepseek reasoning_content"] + "\n\n" + THINKING["openrouter reasoning"]
    assert sent == want, sent
    from kazma_ui.turn_document import _thinking_of as thinking_of

    assert thinking_of(row.get("parts") or []) == want


def test_a_crashed_turn_keeps_its_thinking(tmp_path, monkeypatch):
    """L5: the graph fails after the model thought; the crash write commits
    what was queued first, so the turn keeps its thinking."""
    frames, row = _turn(tmp_path, monkeypatch, shown=True, crash=True)
    assert _frames_of(frames, "error"), "the turn did not fail"
    from kazma_ui.turn_document import _thinking_of as thinking_of

    assert thinking_of(row.get("parts") or []) == THINKING["deepseek reasoning_content"]


class _Clock:
    def __init__(self, step: float) -> None:
        self.now, self.step = 100.0, step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


async def test_thinking_pieces_are_sent_together(_thread, monkeypatch):
    """M3: a provider's many small thinking chunks go out as a few frames
    (at most every ``THINKING_FRAME_S``), all the text kept, the last of it
    before the first answer token."""
    from kazma_core import llm_stream
    from kazma_core.llm_stream import StreamDelta, invoke_llm_chat, register_delta_queue, unregister_delta_queue

    monkeypatch.setattr(llm_stream, "_now", _Clock(0.01))
    pieces = [f"word{i} " for i in range(300)]

    class _Thinks:
        async def chat_stream(self, *a, **kw):
            for p in pieces:
                yield StreamDelta(thinking=p)
            yield StreamDelta(content=ANSWER)
            yield StreamDelta(response=type("R", (), {"content": ANSWER, "thinking": ""})())

        async def chat(self, *a, **kw):  # pragma: no cover - not reached
            raise AssertionError

    queue: asyncio.Queue = asyncio.Queue()
    register_delta_queue("th-think", queue, thinking=True)
    try:
        await invoke_llm_chat(_Thinks(), [{"role": "user", "content": "when?"}])
    finally:
        unregister_delta_queue("th-think")
    events = [e["event"] for e in _drain(queue)]
    thoughts = _THOUGHTS.pop("th-think", [])
    assert "".join(thoughts) == "".join(pieces)
    assert len(thoughts) <= 300 * 0.01 / llm_stream.THINKING_FRAME_S + 3, len(thoughts)
    assert events.index("on_chat_model_stream") > max(
        i for i, e in enumerate(events) if e == "on_chat_model_thinking")


def test_the_kept_thinking_is_bounded():
    """M3: what a turn keeps of one stretch's thinking is bounded: its head
    and its newest tail, the same head as it grows."""
    from kazma_ui.sse_chat._streaming import THINKING_KEEP_CHARS, _bounded_thinking, _ThinkingText

    text = _ThinkingText("s1")
    for i in range(5000):
        text.add(f"step {i}. ")
    kept = text.text
    assert len(kept) <= THINKING_KEEP_CHARS + 16
    assert kept.startswith("step 0. step 1. ") and kept.rstrip().endswith("step 4999.")
    assert "[…]" in kept
    assert _bounded_thinking("short") == "short"
    assert _bounded_thinking(kept + "more") .startswith(kept[: THINKING_KEEP_CHARS // 2])


def test_a_key_switch_does_not_send_the_thinking_twice(monkeypatch):
    """L4: a key refused after the call had thought: the next key's call
    thinks again, and its thinking is not sent a second time."""
    from kazma_core.llm_provider import LLMConfig, LLMError, LLMProvider, LLMResponse
    from kazma_core.llm_stream import StreamDelta

    client = LLMProvider(LLMConfig(base_url="https://api.example.com/v1", api_key="k", model="m"))
    attempts = []

    async def _once(*a, **kw):
        attempts.append(1)
        yield StreamDelta(thinking="The user asks when.")
        if len(attempts) == 1:
            raise LLMError("key refused", transient=False)
        yield StreamDelta(content=ANSWER)
        yield StreamDelta(response=LLMResponse(content=ANSWER))

    async def _switch(exc):
        return True

    client._chat_stream_once = _once
    client._switch_key_after = _switch

    async def _run():
        return [d async for d in client.chat_stream([{"role": "user", "content": "when?"}])]

    deltas = asyncio.run(_run())
    assert len(attempts) == 2
    assert [d.thinking for d in deltas if d.thinking] == ["The user asks when."]
    assert "".join(d.content for d in deltas) == ANSWER


def test_a_dropped_thinking_piece_is_said_once(caplog, _thread):
    """L5: thinking dropped from a full queue is a WARNING, once per thread."""
    import logging

    from kazma_core.llm_stream import _emit_thinking_delta, register_delta_queue, unregister_delta_queue

    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    register_delta_queue("th-think", queue, thinking=True)
    try:
        with caplog.at_level(logging.WARNING, logger="kazma_core.llm_stream"):
            results = [_emit_thinking_delta("x") for _ in range(4)]
    finally:
        unregister_delta_queue("th-think")
    assert results == [True, False, False, False]
    said = [r for r in caplog.records if r.name == "kazma_core.llm_stream" and "dropped" in r.getMessage()]
    assert len(said) == 1 and said[0].levelno == logging.WARNING
