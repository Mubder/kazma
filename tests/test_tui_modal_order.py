from __future__ import annotations

import logging

import httpx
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

    (tmp_path / "prefs.json").write_text("{}")
    monkeypatch.setattr("kazma_tui.memory_panel._probe_health", lambda: {"status": "test"})
    monkeypatch.setattr("kazma_tui.dashboard.MetricsDashboard._get_hardware_monitor", lambda self: None)
    monkeypatch.setattr("kazma_tui.dashboard.MetricsDashboard._get_metrics_collector", lambda self: None)
    from tests.e2e._unified_turn_harness import new_session_id
    pending = []

    def server(req):
        return httpx.Response(200, json={"pending": pending, "status": "ok", "documents": [], "tasks": [],
                                         "workers": [], "memory": {"memory.enabled": True}})

    app = KazmaTUI()
    app.terminal_client.http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(server))
    import threading
    loop_thread = threading.get_ident()
    saved = []
    save = app.theme_manager._write_preferences

    def persist():
        saved.append(threading.get_ident())
        return save()

    monkeypatch.setattr(app.theme_manager, "_write_preferences", persist)
    async with app.run_test(size=(150, 50)) as pilot:
        for screen in (TutorialScreen(), ModelPicker(), ConfirmDialog("Example"),
                       EditorScreen("sample.txt", tmp_path), PromptScreen("Example"), CommandPalette()):
            await app.push_screen(screen)
            await pilot.pause()
            await app.pop_screen()
        app.action_toggle_nav()
        from kazma_tui.nav_rail import NAV_ITEMS
        for tab, _, _ in NAV_ITEMS:
            app.action_goto_tab(tab)
            await pilot.pause()
            assert app.query_one("#main-tabs").active == tab
        await app.push_screen(CommandConsole())
        app.screen._execute_command("theme", "light")
        await pilot.pause()
        assert isinstance(app.screen, Toast) and app.screen.level == "success"
        assert app.theme_manager.current_theme == "light"
        assert saved and loop_thread not in saved
        await app.pop_screen()
        await app.pop_screen()
        await app.push_screen(CommandPalette())
        app.screen._execute_command("tab:chat")
        await pilot.pause()
        assert app.query_one("#main-tabs").active == "chat"
        pending.append(dict(thread_id=new_session_id(), interrupt_id="g", tool_name="file_read"))
        await app._poll_approvals()
        await pilot.pause()
        assert isinstance(app.screen, HitlApprovalScreen)
        assert "$panel:" not in app.CSS
