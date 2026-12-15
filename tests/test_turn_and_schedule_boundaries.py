"""Narrow handoff races, forced without real clients, clocks or providers."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock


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
