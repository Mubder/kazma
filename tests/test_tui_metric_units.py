from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from textual.app import App

from kazma_core.swarm.metrics import MetricsCollector
from kazma_tui.dashboard import MetricsDashboard
from kazma_tui.memory_panel import MemoryHealthPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_worker_seconds_and_local_counters(monkeypatch):
    collector = MetricsCollector()
    collector.record(worker="sample", duration=2)
    store = SimpleNamespace(stats=lambda: {"total_tokens": 12345}, recent=lambda limit: [])
    monkeypatch.setattr(MetricsDashboard, "_get_hardware_monitor", lambda self: None)
    monkeypatch.setattr(MemoryHealthPanel, "on_mount", lambda self: None)
    monkeypatch.setattr("kazma_tui.dashboard.request", AsyncMock(return_value={"workers": [{"name": "A"}]}))
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry",
                        lambda: SimpleNamespace(get_active_profile=lambda: {"provider": "Example"}))

    class Host(App):
        def compose(self):
            yield MetricsDashboard(metrics_collector=collector, trace_store=store)

    async with Host().run_test(size=(140, 48)) as p:
        await p.app.query_one(MetricsDashboard)._do_refresh()
        q = p.app.query_one
        assert q("#metric-latency")._value == "2000.0ms"
        assert q("#metric-latency")._status == "warning"
        assert "total" in q("#metric-tokens-today")._label
        assert q("#metric-tokens-today")._value == "12,345"
        assert q("#metric-provider")._value == "Example"
