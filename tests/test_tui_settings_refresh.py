from __future__ import annotations

import logging

import pytest
from textual.app import App

from kazma_tui.settings_panel import SettingsPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_settings_reads_refresh_and_refusal(monkeypatch):
    writes, reads = [], []

    async def server(method, path, payload=None):
        if method == "GET":
            reads.append(path)
            return {"memory": {"memory.enabled": True, "memory.v2.recall_ttl_days": 10 * len(reads)}}
        writes.append(payload)
        return {"status": "error" if len(writes) == 1 else "ok"}

    monkeypatch.setattr("kazma_tui.settings_panel.request", server)
    monkeypatch.setattr("kazma_core.runtime.local_api.request_json", lambda *a, **kw: pytest.fail("blocking HTTP"))

    class Host(App):
        def compose(self):
            yield SettingsPanel()

    async with Host().run_test(size=(120, 44)) as p:
        await p.pause()
        panel = p.app.query_one(SettingsPanel)
        options = panel.query_one("#settings-toggles")
        field = panel.query_one("#v2-input-memory-v2-recall_ttl_days")
        assert field.value == "10" and not writes
        panel.action_refresh_settings()
        await p.pause()
        assert field.value == "20" and len(reads) == 2
        options.deselect("memory.enabled")
        await p.pause()
        assert "memory.enabled" in options.selected and len(writes) == 1
        options.deselect("memory.enabled")
        await p.pause()
        assert "memory.enabled" not in options.selected and len(writes) == 2
        options.deselect("safety.hitl_enabled")
        await p.pause()
        assert "safety.hitl_enabled" in options.selected and len(writes) == 2
