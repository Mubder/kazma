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
    monkeypatch.setattr(season_load.TerminalClient, "http_client", AsyncMock())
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


@pytest.mark.asyncio
async def test_restore_reload_failure_does_not_show_old_transcript():
    from kazma_tui.i18n import handoff
    panel = ChatPanel()
    panel._session_id = "s"
    panel._last_response = "old"
    panel._messages = [{"content": "old"}]
    panel._api = AsyncMock(side_effect=[{"snapshots": [{"id": "abcdef12"}]}, {"ok": True}])
    panel.write = Mock()
    panel._load_season_messages = AsyncMock(side_effect=ValueError("fixture"))
    await panel._cmd_replay("/replay abcdef12 extra")
    panel._api.assert_not_awaited()
    assert panel._last_response == "old"
    await panel._cmd_replay("/replay abcdef12")
    assert not panel._messages and not panel._last_response
    panel.write.assert_called_with("error", handoff("session.web"))


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [{"ok": True, "cleared": 3}, {"ok": False}, None])
async def test_replay_clear_deletes_this_chats_steps_or_says_it_is_unconfirmed(answer):
    """The terminal is a control for a chat's saved steps: the web page has no
    Delete, so handing ``/replay clear`` to it left the route uncalled."""
    from kazma_tui.client import Unavailable
    from kazma_tui.i18n import word

    panel = ChatPanel()
    panel._session_id = panel._thread_id = "chat one"
    panel._api = AsyncMock(side_effect=Unavailable) if answer is None else AsyncMock(return_value=answer)
    panel.write = Mock()
    await panel._cmd_replay("/replay clear")
    panel._api.assert_awaited_once_with("DELETE", "/api/replay/threads/chat%20one")
    if answer and answer["ok"]:
        panel.write.assert_called_once_with("system", word("replay.cleared", count=3))
    else:
        panel.write.assert_called_once_with("error", word("replay.clear_unconfirmed"))
