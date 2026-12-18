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


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_swarm_tour_points_to_web_chat(lang):
    from types import SimpleNamespace
    from kazma_tui.i18n import word

    app = App()
    app.theme_manager = SimpleNamespace(language=lang)
    async with app.run_test(size=(130, 42)) as pilot:
        screen = TutorialScreen()
        await app.push_screen(screen)
        label = screen.query_one("#tutorial-message")
        assert "/chat" not in str(label.render())
        screen.current_step = next(i for i, (_, key) in enumerate(screen.STEPS) if key == "tour.swarm")
        screen._update_step()
        await pilot.pause()
        assert word("tour.tools", lang=lang) in str(label.render())
        assert "/chat" in str(label.render())
