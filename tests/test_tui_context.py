from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_tui.chat import ChatPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_billing_is_not_a_context_gauge():
    panel = ChatPanel()
    panel.write = Mock()
    panel._session_id = "s"
    panel._api = AsyncMock(side_effect=[{"max_context_tokens": 100000},
                                        {"messages": [], "total_tokens": 300000}])
    await panel._cmd_context()
    text = panel.write.call_args.args[1]
    assert "100,000" in text and "300,000" in text
    assert "%" not in text and "Billed" in text
