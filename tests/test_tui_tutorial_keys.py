from __future__ import annotations

import logging

import pytest
from textual.app import App

from kazma_tui.app import KazmaTUI
from kazma_tui.widgets.tutorial import TutorialScreen

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_copy_shortcut_tracks_binding():
    key = next(b.key for b in KazmaTUI.BINDINGS if b.action == "copy_clipboard")
    async with App().run_test(size=(130, 42)) as p:
        await p.app.push_screen(TutorialScreen())
        await p.click("#btn-next")
        message = str(p.app.screen.query_one("#tutorial-message").render())
        assert key.title() in message and "Ctrl+C " not in message
