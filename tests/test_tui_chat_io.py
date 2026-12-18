from __future__ import annotations

import logging
import threading
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_tui.chat import ChatPanel
from kazma_tui.i18n import word

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize("private", [True, False])
async def test_export_checks_permissions_off_loop(private, monkeypatch, tmp_path):
    caller = threading.get_ident()
    paths = []

    def save(path, content):
        assert threading.get_ident() != caller
        assert "answer" in content
        paths.append(path.suffix)
        return private

    monkeypatch.setattr("kazma_core.paths.exports_dir", lambda: tmp_path)
    monkeypatch.setattr("kazma_core.security.file_access.write_private", save)
    panel = ChatPanel()
    panel._session_id = "id"
    panel._session_message_payload = AsyncMock(return_value=([{"content": "answer"}], 10, 0))
    panel.write = Mock()
    await panel._cmd_export()
    assert paths == ([".md", ".json"] if private else [".md"])
    assert (panel.write.call_args.args[1] == word("export.failure")) is not private
