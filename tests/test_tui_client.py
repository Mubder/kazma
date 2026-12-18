from __future__ import annotations

import logging

import httpx
import pytest

from kazma_tui.client import TerminalClient
from kazma_tui.turn import Turn
from tests.e2e._unified_turn_harness import new_session_id

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize("offline", [False, True])
async def test_only_discovery_moves_between_servers(monkeypatch, offline):
    calls = []

    def server(req):
        calls.append((req.url.host, req.method))
        if req.url.host == "first" and offline:
            raise httpx.ConnectError("fixture")
        if req.method == "POST":
            raise httpx.ReadTimeout("ambiguous")
        return httpx.Response(200, json={"generating": True})

    http = httpx.AsyncClient(transport=httpx.MockTransport(server))
    monkeypatch.setattr("kazma_tui.client._open", lambda: http)
    monkeypatch.setattr("kazma_tui.client.local_api.candidate_api_bases", lambda: ["http://first", "http://second"])
    pool = TerminalClient()
    target = "second" if offline else "first"
    try:
        turn = Turn(new_session_id())
        await turn.run(pool, text="once", model="", workspace_id="", paint=lambda: None)
        assert turn.state == "recover"
        assert calls == [("first", "GET"), (target, "POST"), (target, "GET")]
        assert await pool.http_client() is http
    finally:
        await pool.close()
    assert http.is_closed
