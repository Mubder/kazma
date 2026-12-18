from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_tui import season_load
from kazma_tui.chat import ChatPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["/reset", "/session new"])
async def test_new_chat_drops_previous_state(cmd):
    panel = ChatPanel()
    panel.write = Mock()
    panel._session_id = panel._thread_id = panel._last_response = "old"
    panel._workspace_id = panel._session_model = "old"
    panel._messages = [{"content": "old"}]
    if cmd == "/reset":
        panel._handle_command(cmd)
    else:
        await panel._cmd_sessions(cmd)
    assert panel._session_id and panel._session_id != "old"
    assert panel._thread_id == panel._session_id
    assert not (panel._messages or panel._session_model or panel._workspace_id or panel._last_response)


@pytest.mark.asyncio
async def test_server_transcript_even_when_empty(monkeypatch):
    row = dict(role="assistant", content="final", turn_id="t", lifecycle="closed", parts=[{"type": "text"}])
    assert season_load.coerce_visible_messages([row]) == [row]
    monkeypatch.setattr(season_load, "local_season_messages", lambda *a: [{"content": "old"}])
    monkeypatch.setattr(season_load.TerminalClient, "connection", AsyncMock())
    monkeypatch.setattr(season_load, "fetch_season_messages_http_async", AsyncMock(side_effect=[[row], []]))
    assert await season_load.load_season_messages_async("s") == [row]
    assert await season_load.load_season_messages_async("s") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", [False, True])
async def test_only_adopt_saved_fork(saved, monkeypatch):
    panel = ChatPanel()
    panel._session_id = "old"
    panel._api = AsyncMock(side_effect=[{"snapshots": [{"id": "abcdef12"}]},
                                       {"new_thread_id": "new", "chat_saved": saved}])
    panel.write = Mock()
    monkeypatch.setattr(season_load, "load_season_messages_async", AsyncMock(return_value=[]))
    await panel._cmd_fork("/fork abcdef12")
    assert panel._session_id == ("new" if saved else "old")
    assert ("not saved" in panel.write.call_args.args[1]) == (not saved)
