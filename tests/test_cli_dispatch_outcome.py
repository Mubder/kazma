from __future__ import annotations

import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from kazma_cli import swarm
from rich.console import Console


@pytest.mark.parametrize("status, failed", [
    ("failed", True), ("error", True), ("timeout", True), ("cancelled", True),
    ("running", False), ("paused", False), ("success", False),
])
async def test_failed_dispatch(monkeypatch, status, failed):
    monkeypatch.setattr(swarm.httpx, "AsyncClient", MagicMock())
    monkeypatch.setattr(swarm, "shared_ssl_context", lambda: None)
    monkeypatch.setattr(
        swarm,
        "_request",
        AsyncMock(
            return_value={
                "status": "ok",
                "result_status": status,
                "error": "No worker finished" if failed else None,
                "results": [],
                "dispatched": ["a"],
                "task_id": "t",
            }
        ),
    )
    stream = io.StringIO()
    monkeypatch.setattr(swarm, "console", Console(file=stream, color_system=None))
    rc = await swarm._do_dispatch("http://unused.invalid", ["a"], "prompt", "", "dispatch")
    assert (rc != 0, "No worker finished" in stream.getvalue()) == (failed, failed)
    if status != "success":
        assert status in stream.getvalue()
