from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kazma_tui.app import KazmaTUI
from kazma_tui.widgets.status_bar import KazmaStatusBar

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_server_indicator_requires_response_and_profile(monkeypatch, tmp_path):
    from kazma_tui.header import KazmaHeader
    from kazma_tui.nav_rail import NavRail
    from textual.widgets import TabbedContent, TabPane

    class Shell(KazmaTUI):
        def compose(self):
            yield KazmaHeader()
            yield NavRail(id="nav-rail")
            with TabbedContent(id="main-tabs"):
                yield TabPane("Home", id="dashboard")
            yield KazmaStatusBar(id="status-bar")

    path = tmp_path / "prefs.json"
    path.write_text("{}")
    monkeypatch.setattr("kazma_core.paths.preferences_path", lambda: path)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", Mock())
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry",
                        lambda: SimpleNamespace(get_active_profile=lambda: {"provider": "Fixture", "model": "demo"}))
    app = Shell()
    app.terminal_client.json = AsyncMock(side_effect=RuntimeError("offline"))
    async with app.run_test() as p:
        await p.pause()
        from kazma_tui.i18n import word
        header = app.query_one(KazmaHeader)
        monkeypatch.setattr("kazma_tui.header._get_model_registry", Mock(side_effect=RuntimeError("offline")))
        app.theme_manager._preferences["language"] = "ar"
        await header._update_profile()
        assert word("server.nomodel", lang="ar") in str(header.render())
        assert "Fixture" in str(app.query_one("#model-info").render())
        assert app.query_one("#status-indicator").status == "offline"
        app.terminal_client.json = AsyncMock(return_value={"status": "ok"})
        await app._server_status()
        assert app.query_one("#status-indicator").status == "online"
