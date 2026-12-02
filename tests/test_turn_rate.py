"""Tokens per second under each answer: output tokens over generation time.

A reply's footer said "79,074 tokens · $0.0000 · 15.3s · SparkLLM/Spark-X2.6-4B";
the owner asked for the rate beside it (2026-12-02).

- A streamed call is timed from its first output chunk to its last
  (``llm_stream.GenerationClock``, ticked in each provider's own stream loop
  on text, reasoning and a tool call's arguments). A call that did not
  stream is timed by its own duration. A tool's time is never in it.
- Every answered call's ledger row keeps ``generation_ms`` beside
  ``completion_tokens``. A turn's rate is the sum of the one over the sum of
  the other, over the calls that reported output tokens and were timed
  (``llm_ledger.turn_generation``, ``kazma_ui.turn_usage.turn_rate``): the
  done frame's ``tokens_per_second`` and the stored row's.
- A turn whose provider reported no output tokens shows no rate: never a
  guess.

Gates: every ledger write of an answered call records its generation time,
and every provider class with a stream loop of its own times it; each with a
planted control.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from kazma_core.observability import llm_ledger

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_ledger, "_conn", None)
    conn = llm_ledger._get_conn(str(tmp_path / "llm_calls.db"))
    yield llm_ledger
    conn.close()


class _Ticks:
    """A monotonic clock that moves a fixed step per reading."""

    def __init__(self, step: float) -> None:
        self.now, self.step = 100.0, step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


# ── the clock ───────────────────────────────────────────────────────────


def test_the_clock_runs_from_the_first_output_chunk_to_the_last(monkeypatch) -> None:
    from kazma_core import llm_stream

    monkeypatch.setattr(llm_stream, "_now", _Ticks(0.5))
    clock = llm_stream.GenerationClock()
    assert clock.generation_ms is None  # nothing streamed
    clock.tick()
    assert clock.generation_ms is None  # one chunk is no window: the call's duration answers
    clock.tick()
    clock.tick()
    assert clock.generation_ms == pytest.approx(1000.0)


_STREAM = (
    # The role arrives before any token: no output yet.
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n'
    # Hidden reasoning is output: its tokens are in completion_tokens.
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[{"index":0,"delta":{"reasoning_content":"hm"}}]}\n\n'
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[{"index":0,"delta":{"content":"Hello"}}]}\n\n'
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[{"index":0,"delta":{"content":" there."}}]}\n\n'
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
    'data: {"model":"SparkLLM/Spark-X2.6-4B","choices":[],'
    '"usage":{"prompt_tokens":40,"completion_tokens":12,"total_tokens":52}}\n\n'
    "data: [DONE]\n\n"
)


def _local_provider():
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    base = "http://127.0.0.1:11434/v1"

    def handle(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, text=_STREAM, headers={"content-type": "text/event-stream"})
        # The model takes a moment to answer (Windows' clock does not see an
        # instant one: 15.6 ms steps).
        time.sleep(0.05)
        return httpx.Response(200, json={
            "model": "SparkLLM/Spark-X2.6-4B",
            "choices": [{"message": {"content": "Hello there."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52}})

    provider = LLMProvider(LLMConfig(base_url=base, api_key="", model="SparkLLM/Spark-X2.6-4B"))
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url=base)

    async def get_client():
        return client

    provider._get_client = get_client
    return provider


@pytest.mark.asyncio
async def test_a_streamed_call_is_timed_from_its_first_output_chunk(monkeypatch) -> None:
    from kazma_core import llm_stream

    monkeypatch.setattr(llm_stream, "_now", _Ticks(0.25))
    response = None
    async for delta in _local_provider().chat_stream([{"role": "user", "content": "hi"}]):
        if delta.response is not None:
            response = delta.response
    # Three chunks carried output (the reasoning and two words): two steps
    # between the first and the last. The role chunk, the finish and the
    # usage carried none.
    assert response is not None and response.generation_ms == pytest.approx(500.0)
    assert response.usage["completion_tokens"] == 12
    assert llm_ledger.generation_ms_of(response) == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_a_call_that_did_not_stream_is_timed_by_its_duration() -> None:
    response = await _local_provider().chat([{"role": "user", "content": "hi"}])
    assert response.generation_ms is None
    assert response.duration_ms >= 40
    assert llm_ledger.generation_ms_of(response) == pytest.approx(response.duration_ms)
    # Nothing known at all: no time, never a made-up one.
    assert llm_ledger.generation_ms_of(None) == 0.0


# ── the ledger and the turn's rate ──────────────────────────────────────


def test_a_turns_rate_is_its_output_tokens_over_its_generation_time(ledger) -> None:
    from kazma_ui.turn_usage import turn_rate

    ledger.record_llm_call(turn_id="t", prompt_tokens=900, completion_tokens=100, generation_ms=2000.0,
                           duration_ms=9000.0)
    ledger.record_llm_call(turn_id="t", prompt_tokens=900, completion_tokens=50, generation_ms=1000.0,
                           duration_ms=6000.0)
    # A call whose provider reported no output tokens adds nothing to either side.
    ledger.record_llm_call(turn_id="t", prompt_tokens=900, completion_tokens=0, generation_ms=700.0)
    # A failed call is not generation.
    ledger.record_llm_call(turn_id="t", completion_tokens=30, generation_ms=500.0, status="error")
    # Another turn's call is not this turn's.
    ledger.record_llm_call(turn_id="u", completion_tokens=999, generation_ms=1.0)
    assert ledger.turn_generation("t") == (150, pytest.approx(3000.0))
    assert turn_rate("t") == 50.0
    # Negative control: the calls' whole durations (prompt reading included)
    # give another number -- the rate is not the wall clock's.
    assert round(150 / 15.0, 1) != turn_rate("t")


def test_no_output_tokens_no_rate(ledger) -> None:
    from kazma_ui.turn_usage import turn_rate

    ledger.record_llm_call(turn_id="quiet", prompt_tokens=500, completion_tokens=0, generation_ms=1200.0)
    ledger.record_llm_call(turn_id="untimed", prompt_tokens=500, completion_tokens=40)
    assert turn_rate("quiet") is None
    assert turn_rate("untimed") is None
    assert turn_rate("") is None and turn_rate("never") is None


def test_a_ledger_from_before_the_column_is_migrated(tmp_path, monkeypatch) -> None:
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE llm_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,"
        " thread_id TEXT DEFAULT '', iteration INTEGER DEFAULT 0, provider TEXT DEFAULT '',"
        " model TEXT DEFAULT '', prompt_tokens INTEGER DEFAULT 0, completion_tokens INTEGER"
        " DEFAULT 0, total_tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0.0, duration_ms"
        " REAL DEFAULT 0.0, status TEXT DEFAULT 'ok', error_kind TEXT DEFAULT '',"
        " failover_from TEXT DEFAULT '', turn_id TEXT DEFAULT '')"
    )
    # A row from before: its duration is known, its generation is not.
    old.execute("INSERT INTO llm_calls (ts, completion_tokens, duration_ms, turn_id)"
                " VALUES ('2026-12-01T00:00:00', 80, 4000, 'old')")
    old.commit()
    old.close()
    monkeypatch.setattr(llm_ledger, "_conn", None)
    conn = llm_ledger._get_conn(str(path))
    try:
        assert "generation_ms" in {r[1] for r in conn.execute("PRAGMA table_info(llm_calls)")}
        assert llm_ledger.turn_generation("old") == (0, 0.0), "an old row is never guessed from its duration"
    finally:
        conn.close()


# ── the done frame and the stored row, through the real streamer ────────


def _frames_of(frames: list[str], event: str) -> list[dict[str, Any]]:
    out = []
    for frame in frames:
        body = frame.lstrip("id: 0123456789\n")
        if body.startswith(f"event: {event}"):
            out.append(json.loads(body.split("data: ", 1)[1].split("\n\n", 1)[0]))
    return out


def _turn_through_the_streamer(tmp_path, monkeypatch, turn: str, calls: list[dict[str, Any]]):
    monkeypatch.setattr("kazma_core.paths.data_dir", lambda *, create=True: tmp_path)
    from kazma_ui.session_manager import get_session_manager, reset_session_manager
    from kazma_ui.sse_chat import _stream_langgraph_events

    reset_session_manager()
    asked = datetime.now(UTC) - timedelta(seconds=20)
    sess = get_session_manager().get_or_create(f"sess-{turn}")
    sess.messages = [
        {"role": "user", "content": "q", "ts": asked.isoformat()},
        {"role": "assistant", "turn_id": turn, "ts": asked.isoformat(), "content": ""},
    ]

    async def _segment(*args, **kwargs):
        for call in calls:
            await llm_ledger.arecord_llm_call(**call)
        yield {
            "event": "on_chain_end",
            "data": {"output": {"messages": [{"role": "assistant", "content": "done."}]}},
            "name": "__end__",
        }

    graph = MagicMock()
    graph.astream_events.side_effect = _segment

    async def _collect():
        return [f async for f in _stream_langgraph_events(
            graph, {"messages": []}, {"configurable": {"thread_id": f"th-{turn}"}},
            thread_id=f"th-{turn}", session_id=f"sess-{turn}", reply_turn_id=turn,
        )]

    done = _frames_of(asyncio.run(_collect()), "done")[-1]
    row = next(m for m in get_session_manager().get(f"sess-{turn}").messages
               if m.get("role") == "assistant" and m.get("turn_id") == turn)
    return done, row


def test_the_done_frame_and_the_row_carry_the_turns_rate(ledger, tmp_path, monkeypatch) -> None:
    done, row = _turn_through_the_streamer(tmp_path, monkeypatch, "turn-r", [
        {"prompt_tokens": 39_000, "completion_tokens": 90, "generation_ms": 3000.0, "duration_ms": 9200.0},
        {"prompt_tokens": 39_000, "completion_tokens": 30, "generation_ms": 1000.0, "duration_ms": 5400.0},
    ])
    assert done["tokens_per_second"] == 30.0, done
    assert row["tokens_per_second"] == 30.0, row


def test_a_turn_without_output_tokens_carries_no_rate(ledger, tmp_path, monkeypatch) -> None:
    done, row = _turn_through_the_streamer(tmp_path, monkeypatch, "turn-q", [
        {"prompt_tokens": 39_000, "completion_tokens": 0, "generation_ms": 3000.0, "duration_ms": 9200.0},
    ])
    assert done["tokens_per_second"] is None, done
    assert "tokens_per_second" not in row, row
    assert done["tokens"] == 39_000  # the rest of the line is still there


def test_the_rate_is_a_row_field_the_history_returns() -> None:
    from kazma_ui.reply_sink import CLIENT_ROW_FIELDS

    assert "tokens_per_second" in CLIENT_ROW_FIELDS


# ── gates ───────────────────────────────────────────────────────────────

_LEDGER_WRITERS = frozenset({"arecord_llm_call", "record_llm_call", "_record"})


def _name_of(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def untimed_answered_calls(source: str) -> list[int]:
    """Lines of ledger writes for an ANSWERED call (they pass its ``usage``)
    that do not pass its ``generation_ms``."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and _name_of(node.func) in _LEDGER_WRITERS:
            names = {k.arg for k in node.keywords}
            if "usage" in names and "generation_ms" not in names:
                lines.append(node.lineno)
    return lines


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "_tests/" not in rel and "/tests/" not in rel}


def test_every_answered_call_records_its_generation_time() -> None:
    found = {rel: lines for rel, src in _product_sources().items()
             if "usage=" in src and (lines := untimed_answered_calls(src))}
    assert not found, ("A ledger write of an answered call without generation_ms: the turn's "
                       f"tokens per second would leave it out (llm_ledger.generation_ms_of): {found}")


def test_the_writer_gate_catches_an_untimed_write() -> None:
    planted = ("async def f(r):\n"
               "    await arecord_llm_call(model='m', usage=r.usage, status='ok')\n"
               "    await arecord_llm_call(model='m', usage=r.usage, generation_ms=generation_ms_of(r))\n"
               "    await arecord_llm_call(model='m', status='error')\n")
    assert untimed_answered_calls(planted) == [2]


def _stream_loops_untimed(source: str) -> list[str]:
    """Classes whose own ``chat_stream`` reads a stream (it does not only hand
    the call to ``super()`` or to the class itself) and never starts a
    :class:`GenerationClock`."""
    untimed = []
    for cls in ast.walk(ast.parse(source)):
        if not isinstance(cls, ast.ClassDef):
            continue
        methods = {m.name: m for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
        stream = methods.get("chat_stream")
        if stream is None:
            continue
        loops = [n for n in ast.walk(stream) if isinstance(n, ast.AsyncFor | ast.For)]
        reads_stream = any(not (isinstance(n.iter, ast.Call) and _name_of(n.iter.func) in
                                {"chat_stream", "_chat_stream_once"}) for n in loops)
        clocked = any(isinstance(n, ast.Name) and n.id == "GenerationClock"
                      for m in methods.values() for n in ast.walk(m))
        if reads_stream and not clocked:
            untimed.append(cls.name)
    return untimed


def test_every_provider_stream_loop_times_its_generation() -> None:
    """Every wire format's client (``provider_adapters._ADAPTERS``, the one
    table every registry path builds from)."""
    import importlib.util

    from kazma_core import provider_adapters

    files = {Path(importlib.util.find_spec(target.split(":", 1)[0]).origin)
             for target in provider_adapters._ADAPTERS.values()}
    assert len(files) == len(provider_adapters._ADAPTERS)
    untimed = {f.name: names for f in files if (names := _stream_loops_untimed(f.read_text(encoding="utf-8")))}
    assert not untimed, f"a provider's own stream loop with no GenerationClock: {untimed}"


def test_the_stream_gate_catches_an_untimed_loop() -> None:
    planted = '''
class Timed:
    async def chat_stream(self):
        clock = GenerationClock()
        async for line in self.lines():
            clock.tick()
class Delegates:
    async def chat_stream(self):
        async for d in super().chat_stream():
            yield d
class Untimed:
    async def chat_stream(self):
        async for line in self.lines():
            yield line
'''
    assert _stream_loops_untimed(planted) == ["Untimed"]
