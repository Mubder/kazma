from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest

from kazma_tui.app import KazmaTUI
from kazma_tui.dashboard import MetricsDashboard
from kazma_tui.documents import DocumentsPanel
from kazma_tui.memory_panel import MemoryHealthPanel, MemoryTab
from kazma_tui.settings_panel import SettingsPanel
from kazma_tui.swarm import SwarmPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_refresh_reaches_documents_and_settings(monkeypatch, tmp_path):
    prefs = tmp_path / "prefs.json"
    prefs.write_text("{}")
    monkeypatch.setattr("kazma_core.paths.preferences_path", lambda: prefs)
    monkeypatch.setattr(KazmaTUI, "_initialize_core", lambda self: None)
    for kind in (MemoryTab, MemoryHealthPanel, SettingsPanel, SwarmPanel):
        monkeypatch.setattr(kind, "refresh_data", AsyncMock())
    monkeypatch.setattr(MetricsDashboard, "_do_refresh", AsyncMock())
    monkeypatch.setattr("kazma_tui.swarm._live_json_async", AsyncMock(return_value={}))
    monkeypatch.setattr("kazma_tui.traces.TracesPanel._refresh_data", AsyncMock())
    app = KazmaTUI()
    app.terminal_client.json = AsyncMock(return_value={"documents": [], "status": "ok"})
    async with app.run_test(size=(140, 44)) as p:
        app.action_goto_tab("documents")
        await p.pause()
        app.terminal_client.json.reset_mock()
        SettingsPanel.refresh_data.reset_mock()
        app.action_refresh_all()
        await p.pause(.3)
        assert any(c.args[:2] == ("GET", "/api/documents") for c in app.terminal_client.json.await_args_list)
        SettingsPanel.refresh_data.assert_awaited()
        assert app.query_one(DocumentsPanel).is_mounted
