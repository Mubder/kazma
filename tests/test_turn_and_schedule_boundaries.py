"""Narrow handoff races, forced without real clients, clocks or providers."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


async def test_late_close_rejects_new_checkpoint(monkeypatch):
    from kazma_ui import turn_runtime

    save = Mock(return_value=True)
    monkeypatch.setattr(turn_runtime, "persist_reply", save)
    values = {"turn_uid": "second", "messages": [{"role": "user", "content": "another question"},
                                                  {"role": "assistant", "content": "another answer"}]}
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(values=values, next=(), tasks=[])))
    assert not await turn_runtime.close_turn(graph, {}, session_id="chat", thread_id="thread",
                                             turn_id="first", interrupted=False)
    save.assert_not_called()


async def test_overflow_requests_resync_before_idle(monkeypatch):
    from kazma_ui import delivery
    from kazma_ui.sse_chat import _streaming as stream

    broker = delivery.TurnBroker()
    monkeypatch.setattr(delivery, "SUBSCRIBER_QUEUE_MAX", 1)
    monkeypatch.setattr(stream, "get_turn_broker", lambda: broker)
    monkeypatch.setattr(stream, "is_turn_running", lambda tid: True)
    tail = stream._sse_attach_stream("t", "chat", 0, replay_is_history=True)
    try:
        assert "resumed" in await anext(tail)
        for event in ("token", "done", "stream_end"):
            await broker.emit("t", {"type": event, "data": {}})
        assert "resync" in await anext(tail)
        with pytest.raises(StopAsyncIteration):
            await anext(tail)
    finally:
        await tail.aclose()
