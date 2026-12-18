from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest
from textual.app import App

from kazma_tui.editor import EditorScreen
from kazma_tui.files import FilesPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_open_button_uses_the_editor_action(monkeypatch, tmp_path):
    monkeypatch.setattr(EditorScreen, "_load", AsyncMock())
    monkeypatch.setattr(FilesPanel, "_editor_target", staticmethod(lambda path: (path.name, tmp_path)))
    monkeypatch.chdir(tmp_path)

    class Host(App):
        def compose(self):
            yield FilesPanel()

    async with Host().run_test(size=(120, 40)) as p:
        panel = p.app.query_one(FilesPanel)
        await p.click("#open-editor")
        assert not isinstance(p.app.screen, EditorScreen)
        await p.pause(.35)
        panel._selected_path = tmp_path / "sample.txt"
        await p.click("#open-editor")
        await p.pause()
        assert isinstance(p.app.screen, EditorScreen)
        assert p.app.screen.rel_path == "sample.txt"
