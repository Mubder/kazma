from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_core.agent.slash_turns import rewrite_work_slash
from kazma_tui.chat import ChatPanel

logger = logging.getLogger(__name__)


@pytest.mark.parametrize("command", ["", "help", "config", "status", "ls", "list", "broadcast"])
@pytest.mark.asyncio
async def test_control_is_never_a_task(command):
    panel = ChatPanel()
    panel.write = Mock()
    panel._api = AsyncMock(return_value={"workers": []})
    text = "/swarm " + command
    assert rewrite_work_slash(text) is None
    await panel._handle_swarm_command(text)
    panel.write.assert_called_once()
    assert all(call.args[0] == "GET" for call in panel._api.await_args_list)
    assert rewrite_work_slash("/swarm inspect the example")
