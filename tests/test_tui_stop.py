from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest
from textual.app import App

from kazma_tui.chat import ChatPanel
from kazma_tui.i18n import word
from kazma_tui.turn import Turn

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [True, False])
async def test_stop_during_generation(cancelled):
    class Host(App):
        def compose(self):
            yield ChatPanel()

    async with Host().run_test() as p:
        panel = p.app.query_one(ChatPanel)
        panel._busy = True
        panel._turn = Turn("session")
        panel.write = Mock()
        panel._api = AsyncMock(return_value={"ok": cancelled, "cancelled": cancelled})
        inp = panel.query_one("#chat-input")
        inp.focus()
        inp.value = "/stop"
        await p.press("enter")
        await p.pause()
        panel._api.assert_awaited_once_with("POST", "/api/chat/abort", {"session_id": "session"})
        assert (panel.write.call_args.args[1] == word("chat.stopped")) == cancelled
        panel._handle_command("/continue")
        assert "/chat" in panel.write.call_args.args[1]
        assert panel._api.await_count == 1
