from __future__ import annotations

import logging

import pytest

from kazma_tui.app import KazmaTUI
from kazma_tui.widgets.command_bar import CommandConsole
from kazma_tui.widgets.command_palette import CommandPalette
from kazma_tui.widgets.confirm_dialog import ConfirmDialog
from kazma_tui.widgets.hitl_modal import HitlApprovalScreen
from kazma_tui.widgets.model_picker import ModelPicker
from kazma_tui.widgets.toast import Toast
from kazma_tui.widgets.tutorial import TutorialScreen

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_approval_after_navigation(tmp_path, monkeypatch):
    from kazma_tui.editor import EditorScreen, PromptScreen
    from unittest.mock import AsyncMock

    monkeypatch.setattr("kazma_core.paths.preferences_path", lambda: tmp_path / "prefs.json")
    monkeypatch.setattr(EditorScreen, "_load", AsyncMock())
    monkeypatch.setattr(ModelPicker, "_load_models", lambda self: None)
    monkeypatch.setattr(KazmaTUI, "_initialize_core", lambda self: None)
    monkeypatch.setattr("kazma_core.runtime.local_api.candidate_api_bases", lambda: [])

    class Shell(KazmaTUI):
        def compose(self):
            from textual.widgets import TabbedContent, TabPane
            with TabbedContent(id="main-tabs"):
                yield TabPane("Chat", id="chat")
                yield TabPane("Files", id="files")

        def on_mount(self):
            self.theme_manager.apply_theme(self)

    app = Shell()
    async with app.run_test(size=(150, 50)) as pilot:
        for screen in (TutorialScreen(), ModelPicker(), ConfirmDialog("Example"),
                       EditorScreen("sample.txt", tmp_path), PromptScreen("Example"), CommandPalette()):
            await app.push_screen(screen)
            await pilot.pause()
            await app.pop_screen()
        app.action_goto_tab("files")
        await app.push_screen(CommandConsole())
        app.screen._execute_command("theme", "light")
        await pilot.pause()
        assert isinstance(app.screen, Toast) and app.screen.level == "success"
        assert app.theme_manager.current_theme == "light"
        await app.pop_screen()
        await app.pop_screen()
        await app.push_screen(HitlApprovalScreen("t", "file_read", {}))
        await pilot.pause()
        assert isinstance(app.screen, HitlApprovalScreen)
        assert "$panel:" not in app.CSS
