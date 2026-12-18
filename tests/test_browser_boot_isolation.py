"""An empty browser fixture must never launch external services."""
from __future__ import annotations

import asyncio
import socket
import subprocess
from pathlib import Path

import pytest
from kazma_core.mcp.manager import AsyncMCPManager

from tests import _egress_guard
from tests._no_models import background_memory_contained
from tests.e2e._unified_turn_harness import unified_turn_server


@pytest.fixture
def attempts(monkeypatch):
    events = []
    launch = subprocess.Popen.__init__
    connect = socket.socket.connect

    def guarded_launch(self, args, *rest, **kwargs):
        # Local build identity is read during import.
        if isinstance(args, (list, tuple)) and Path(args[0]).stem == "git" and "rev-parse" in args:
            return launch(self, args, *rest, **kwargs)
        events.append("process " + Path(args[0] if isinstance(args, (list, tuple)) else args).name)
        raise OSError("child blocked")

    def guarded_connect(self, address):
        if isinstance(address, tuple) and not _egress_guard.is_local_address(address[0]):
            events.append("connection")
            raise OSError("connection blocked")
        return connect(self, address)

    monkeypatch.setattr(subprocess.Popen, "__init__", guarded_launch)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    return events


def test_browser_boot_stays_local(attempts, monkeypatch):
    # Simulate the module-scoped fixtures which still see the shipped disk seed.
    monkeypatch.setattr("kazma_core.agent_runner.CONFIG_FILE", str(Path(__file__).parents[1] / "kazma.yaml"))
    with unified_turn_server():
        pass
    assert not attempts, ", ".join(attempts)


def test_control_swallowed_attempts_are_visible(attempts):
    with pytest.raises(OSError, match="child blocked"):
        subprocess.Popen(["fixture-child"])
    with socket.socket() as sock, pytest.raises(OSError, match="connection blocked"):
        sock.connect(("192.0.2.1", 443))
    assert attempts == ["process fixture-child", "connection"]


def test_mcp_control_records_an_attempt_even_when_startup_continues():
    with pytest.raises(AssertionError, match="MCP transport"), background_memory_contained():
        asyncio.run(AsyncMCPManager().connect_from_config([{"name": "planted"}]))
