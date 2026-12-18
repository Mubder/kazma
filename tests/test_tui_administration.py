from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_tui.chat import ChatPanel
from kazma_tui.i18n import handoff, word

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_administration_stays_on_the_web():
    panel = ChatPanel()
    panel.write = Mock()
    panel._api = AsyncMock(return_value={"status": "error"})
    for command in ("tools toggle file_write", "model x", "personality x", "export", "memory off extra"):
        await panel._cmd_config("/config " + command)
        panel.write.assert_called_with("system", handoff("settings.admin_web"))
    panel._api.assert_not_awaited()
    await panel._cmd_config("/config memory off")
    panel._api.assert_awaited_once_with("PUT", "/api/settings/single",
                                        {"key": "memory.enabled", "value": False, "category": "memory"})
    assert panel.write.call_args.args[0] == "error"
    panel._api.return_value = {"status": "ok"}
    await panel._cmd_config("/config memory on")
    panel.write.assert_called_with("system", word("settings.saved"))
