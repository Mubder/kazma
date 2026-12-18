"""One HTTP pool per terminal, with an immutable server once connected."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
from textual._context import active_app

from kazma_core.http_tls import shared_ssl_context
from kazma_core.runtime import local_api

logger = logging.getLogger(__name__)


class Unavailable(RuntimeError):
    """Never put response bodies or transport exceptions in the UI."""


def _open() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=local_api.auth_headers(), verify=shared_ssl_context(),
        timeout=httpx.Timeout(8, connect=2), trust_env=False,
    )


class TerminalClient:
    def __init__(self) -> None:
        self.http: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    async def http_client(self) -> httpx.AsyncClient:
        """The terminal's one HTTP client, its server chosen on first use."""
        async with self._lock:
            if self.http is None:
                bases = await asyncio.to_thread(local_api.candidate_api_bases)
                if not bases:
                    raise Unavailable
                client = await asyncio.to_thread(_open)
                try:
                    # Choose the endpoint with a read, never by replaying a write.
                    for base in bases[:-1]:
                        client.base_url = base
                        try:
                            await client.get("/api/status")
                            break
                        except (httpx.ConnectError, httpx.ConnectTimeout):
                            continue
                    else:
                        client.base_url = bases[-1]
                except BaseException:
                    await client.aclose()
                    raise
                self.http = client
            return self.http

    async def json(self, method: str, path: str, payload: Any = None, *, timeout: float = 8) -> Any:
        if not path.startswith("/api/"):
            raise ValueError("Expected an API path")
        try:
            client = await self.http_client()
            req = client.build_request(method, path, json=payload, timeout=timeout,
                                       headers={"Accept": "application/json"})
            response = await client.send(req)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning("Terminal API request failed (%s)", type(exc).__name__)
            raise Unavailable from None

    async def close(self) -> None:
        if self.http is not None:
            await self.http.aclose()
            self.http = None


def current() -> TerminalClient | None:
    return getattr(active_app.get(None), "terminal_client", None)


async def request(method: str, path: str, payload: Any = None, *, timeout: float = 8) -> Any:
    client = current()
    if client is not None:
        return await client.json(method, path, payload, timeout=timeout)
    temporary = TerminalClient()
    try:
        return await temporary.json(method, path, payload, timeout=timeout)
    finally:
        await temporary.close()
