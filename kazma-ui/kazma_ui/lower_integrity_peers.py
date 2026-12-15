"""Refuse a loopback request from a process below Kazma's integrity level.

While Kazma's tools run at Windows' Low integrity level
(``kazma_core.security.low_integrity``), Windows refuses them every write
up, but a loopback socket carries no label: a Low tool that reached Kazma's
own API could have Kazma's Medium server write for it -- a loopback browser
is signed in automatically, and a setting such as a tool hook runs a command
at Medium (review of the trial, 2 Dec 2026, H2). This middleware looks the
loopback peer's process up (``security/peer_integrity``) and answers 403 (an
HTTP request) or closes the socket (a WebSocket) when it is below Medium. A
peer this account cannot open (a service: the Cloudflare tunnel, a reverse
proxy) is not below.

It sits just inside the forwarded-headers layer, which stays outermost
(``kazma_ui.proxy_headers``) and records the TCP peer before a declared
proxy's ``X-Forwarded-For`` replaces the client: the peer is read from that
record (``auth.TCP_PEER_ADDR_SCOPE_KEY``), never from the client a header
named. Live, 127.0.0.1 is a declared proxy (the tunnel), so a Low tool could
otherwise name any visitor and pass as one.

It acts only while tools run at Low (the switch on, or this machine's marker
armed: ``low_integrity.tool_integrity_active``, read at most every few
seconds) and only on Windows; otherwise every request passes untouched.

A peer is looked up when it is a loopback address by the one rule every
peer check asks (``peer_integrity.loopback_peer``: all of 127.0.0.0/8,
``::1``, their IPv4-mapped forms), or when it is the connection's own
server address (a process here that reached a server bound to every
address through this machine's own network address). Until 2026-12 only
three literal addresses were: a Low process that connected from 127.0.0.2
passed unlooked, and with ``KAZMA_TRUST_LAN`` it was signed in as the owner.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from typing import Any

from kazma_core.security.peer_integrity import loopback_peer
from kazma_ui.auth import TCP_PEER_ADDR_SCOPE_KEY

logger = logging.getLogger(__name__)

__all__ = ["LowerIntegrityPeersMiddleware"]

#: Integrity levels are Windows'.
_WINDOWS = sys.platform == "win32"
#: How long the "tools run at Low" answer is reused.
_ACTIVE_TTL_S = 5.0


def _on_this_machine(client: Any, server: Any) -> bool:
    """Whether the peer *client* is a process on this machine: a loopback
    address, or the server's own address."""
    peer = str(client[0] or "").strip().lower()
    return loopback_peer(peer) or peer == str(server[0] or "").strip().lower()


class LowerIntegrityPeersMiddleware:
    """Pure ASGI: no body is read, nothing is buffered."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._active: tuple[bool, float] = (False, 0.0)

    async def _tools_at_low(self) -> bool:
        value, expires = self._active
        if time.monotonic() < expires:
            return value
        from kazma_core.security.low_integrity import tool_integrity_active

        value = await asyncio.to_thread(tool_integrity_active)
        self._active = (value, time.monotonic() + _ACTIVE_TTL_S)
        return value

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        # The TCP peer as the forwarded-headers layer recorded it; the client
        # itself only where nothing rewrote it (this layer on its own).
        client = scope.get(TCP_PEER_ADDR_SCOPE_KEY) if TCP_PEER_ADDR_SCOPE_KEY in scope else scope.get("client")
        if (not _WINDOWS or scope.get("type") not in ("http", "websocket")
                or not client or not scope.get("server") or not _on_this_machine(client, scope["server"])):
            await self.app(scope, receive, send)
            return
        if not await self._tools_at_low():
            await self.app(scope, receive, send)
            return
        from kazma_core.security.peer_integrity import peer_below_medium

        server = scope["server"]
        below = await asyncio.to_thread(peer_below_medium, (client[0], int(client[1])),
                                        (server[0], int(server[1])))
        if not below:
            await self.app(scope, receive, send)
            return
        logger.warning("[peers] refused a %s request from a process below Medium integrity (port %s)",
                       scope["type"], client[1])
        try:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            from kazma_core.security.low_integrity import words

            body = json.dumps({"error": words("integrity.refused.peer", "en"),
                               "error_ar": words("integrity.refused.peer", "ar")}).encode("utf-8")
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode("ascii"))]})
            await send({"type": "http.response.body", "body": body})
        except (OSError, RuntimeError):
            # Outside the client-gone layer: a refused client that went away
            # is not a server error.
            logger.debug("[peers] the refused client went away before its answer")
