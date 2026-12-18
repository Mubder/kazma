from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest
from textual.app import App

from kazma_tui.swarm import ActiveTasksLog
from kazma_tui.widgets.log_stream import LogStream

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_active_and_log_are_literal(monkeypatch):
    tasks = [{"id": "job", "status": "running", "prompt": "[red]sample[/]"}]
    monkeypatch.setattr("kazma_tui.swarm._live_json_async", AsyncMock(return_value={"tasks": tasks}))

    class Host(App):
        def compose(self):
            yield ActiveTasksLog()
            yield LogStream()

    async with Host().run_test() as pilot:
        await pilot.pause()
        active = pilot.app.query_one(ActiveTasksLog)
        log = pilot.app.query_one(LogStream)
        log.handle_bus_event("stream", {"worker_name": "Tester", "content": "[bold]hi[/]"})
        assert "[running] [red]sample[/]" in "".join(row.text for row in active.lines)
        assert "[Tester] [bold]hi[/]" in "".join(row.text for row in log.lines)
        tasks.clear()
        await active.on_show()
        assert "job" not in "".join(row.text for row in active.lines)
