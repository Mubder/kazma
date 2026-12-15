"""Lifecycle regression tests for the async MCP bridge."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from kazma_core.mcp.manager import (
    AsyncMCPManager,
    MCPBridgeError,
    MCPServerHandle,
    UnifiedToolExecutor,
)
from kazma_core.mcp_client import MCPClient, MCPConnectionError, MCPServerConfig


@pytest.mark.asyncio
async def test_repeated_connect_reuses_healthy_server() -> None:
    """A second start must not spawn another process for an active server."""
    manager = AsyncMCPManager()
    calls = 0

    async def connect(name: str, _cfg: dict[str, object]) -> int:
        nonlocal calls
        calls += 1
        manager._servers[name] = MCPServerHandle(
            name=name,
            transport="stdio",
            connected=True,
            tools=[{"name": "read_file"}],
        )
        return 1

    manager._connect_stdio = connect  # type: ignore[method-assign]
    cfg = {"name": "files", "transport": "stdio", "command": ["server"]}

    assert await manager.connect_from_config([cfg]) == 1
    assert await manager.connect_from_config([cfg]) == 1
    assert calls == 1


@pytest.mark.asyncio
async def test_strict_connection_reports_actual_failure() -> None:
    """Connection tests must not turn an error into a misleading zero-tools success."""
    manager = AsyncMCPManager()
    manager._connect_stdio = AsyncMock(  # type: ignore[method-assign]
        side_effect=MCPBridgeError("Command not found: mcp-server")
    )

    with pytest.raises(MCPBridgeError, match="Command not found: mcp-server"):
        await manager.connect_from_config(
            [{"name": "broken", "transport": "stdio", "command": ["mcp-server"]}],
            raise_on_error=True,
        )

    assert manager.connection_errors == {"broken": "Command not found: mcp-server"}


@pytest.mark.asyncio
async def test_tools_discovery_failure_closes_stdio_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed tools/list after initialize must not orphan the child process."""
    manager = AsyncMCPManager()
    process = MagicMock()
    process.stdin = MagicMock()
    process.stdin.drain = AsyncMock()
    process.stdout = MagicMock()
    process.stderr = None
    process.returncode = None
    process.poll.return_value = None
    process.wait.return_value = 0

    async def fake_exec(*_args: object, **_kwargs: object) -> MagicMock:
        return process, None

    async def fake_send(
        _handle: MCPServerHandle,
        method: str,
        _params: dict[str, object] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, object]:
        del timeout
        if method == "tools/list":
            raise MCPBridgeError("tools/list rejected")
        return {}

    monkeypatch.setattr("kazma_core.security.process_budget.start_process_async", fake_exec)
    monkeypatch.setattr(manager, "_send", fake_send)
    monkeypatch.setattr(manager, "_notify", AsyncMock())

    with pytest.raises(MCPBridgeError, match="tools/list rejected"):
        await manager._connect_stdio(
            "broken",
            {"name": "broken", "transport": "stdio", "command": ["server"]},
        )

    process.terminate.assert_called_once()
    process.wait.assert_called_once_with(timeout=5)
    assert "broken" not in manager._servers


@pytest.mark.asyncio
async def test_stdio_requests_keep_write_and_response_together() -> None:
    """Concurrent calls cannot steal one another's line-delimited response."""
    manager = AsyncMCPManager()
    first_read_started = asyncio.Event()
    responses: asyncio.Queue[bytes] = asyncio.Queue()
    writes: list[bytes] = []

    async def readline() -> bytes:
        first_read_started.set()
        return await responses.get()

    stdin = SimpleNamespace(
        write=lambda data: writes.append(data),
        drain=AsyncMock(),
    )
    process = SimpleNamespace(
        stdin=stdin,
        stdout=SimpleNamespace(readline=readline),
        stderr=None,
        returncode=None,
    )
    handle = MCPServerHandle(
        name="files",
        transport="stdio",
        process=process,  # type: ignore[arg-type]
        connected=True,
    )

    first = asyncio.create_task(manager._send_stdio(handle, '{"id": 1}\n'))
    await first_read_started.wait()
    second = asyncio.create_task(manager._send_stdio(handle, '{"id": 2}\n'))
    await asyncio.sleep(0)
    assert writes == [b'{"id": 1}\n']

    await responses.put(b'{"jsonrpc":"2.0","id":1,"result":{"request":1}}\n')
    assert await first == {"request": 1}

    for _ in range(10):
        if len(writes) == 2:
            break
        await asyncio.sleep(0)
    assert writes == [b'{"id": 1}\n', b'{"id": 2}\n']

    await responses.put(b'{"jsonrpc":"2.0","id":2,"result":{"request":2}}\n')
    assert await second == {"request": 2}


def test_namespaced_mcp_tool_keeps_its_description() -> None:
    """Introspection must match the raw descriptor behind the namespace."""
    manager = AsyncMCPManager()
    manager._servers["files"] = MCPServerHandle(
        name="files",
        transport="stdio",
        connected=True,
        tools=[{"name": "read_file", "description": "Read a workspace file."}],
    )

    tools = UnifiedToolExecutor(mcp=manager).list_tools()

    assert tools == [
        {
            "name": "mcp__files__read_file",
            "description": "Read a workspace file.",
            "category": "mcp",
            "server": "files",
        }
    ]


@pytest.mark.asyncio
async def test_legacy_client_stdio_read_uses_configured_timeout() -> None:
    """The temporary test client must not hang forever on an unresponsive server."""
    client = MCPClient()
    read_started = threading.Event()
    release_read = threading.Event()

    def readline(size: int = -1) -> bytes:
        assert size > 0
        read_started.set()
        release_read.wait()
        return b""

    client._config = MCPServerConfig(
        name="slow",
        transport="stdio",
        command=["server"],
        # Long enough for the read's thread to start on a busy machine: at
        # 0.05 s the timeout fired before it did (CI, 2026-12-15).
        timeout=1.0,
    )
    client._process = SimpleNamespace(
        stdin=SimpleNamespace(write=lambda _data: None, flush=lambda: None),
        stdout=SimpleNamespace(readline=readline),
    )
    try:
        with pytest.raises(MCPConnectionError, match="timed out after 1s"):
            await client._send_stdio('{"id": 1}\n')
        assert read_started.is_set()
        assert client.connected is False
    finally:
        release_read.set()
