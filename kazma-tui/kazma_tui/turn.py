"""Terminal projection of one journaled reply. Only the initial POST carries work."""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx

from kazma_tui.client import TerminalClient, Unavailable

logger = logging.getLogger(__name__)


async def frames(response: httpx.Response) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    kind, parts, seq = "", [], ""
    async for line in response.aiter_lines():
        if not line:
            if parts:
                data = json.loads("\n".join(parts))
                if not isinstance(data, dict):
                    raise ValueError("Invalid journal frame")
                if seq:
                    data.setdefault("seq", int(seq))
                yield kind, data
            kind, parts, seq = "", [], ""
            continue
        field, _, value = line.partition(":")
        if field == "event":
            kind = value.strip()
        elif field == "data":
            parts.append(value.lstrip(" "))
        elif field == "id":
            seq = value.strip()
    # An unterminated frame can be a truncated JSON document. Recover by cursor.


@dataclass
class Turn:
    session: str
    turn_id: str = ""
    cursor: int = 0
    thread: str = ""
    draft: str = ""
    answer: str = ""
    state: str = "open"
    tokens: int = 0
    gate: str = ""

    def apply(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "resumed":
            self.thread = data.get("thread_id") or self.thread
            if data.get("gap"):
                self.state = "recover"
            return
        if kind in ("status_update", "status") and data.get("status") == "resync":
            self.state = "recover"
            return
        identity = data.get("turn_id")
        if identity and self.turn_id and identity != self.turn_id:
            return
        seq = int(data.get("seq") or 0)
        if seq and seq <= self.cursor:
            return
        self.cursor = seq or self.cursor
        self.turn_id = identity or self.turn_id
        content = str(data.get("content") or "")
        if kind == "token":
            self.draft += content
        elif kind == "error":
            self.state = "failed"
        elif kind in ("approval_required", "hitl") and not data.get("replay"):
            self.state = "wait" if data.get("state", "pending") == "pending" else "open"
            self.thread = data.get("thread_id") or self.thread
            self.gate = str(data.get("interrupt_id") or "") if self.state == "wait" else ""
        elif kind == "approval_timeout":
            self.state = "open"
        elif kind in ("done", "turn_complete", "capacity"):
            if data.get("stopped_for_shutdown"):
                self.state = "recover"
            elif data.get("interrupted"):
                if self.state != "wait":
                    self.state = "partial"
            elif "content" in data or kind == "capacity":
                self.answer = content or str(data.get("reply") or "")
                self.state = "closed" if self.answer else "empty"
                self.tokens = int(data.get("session_tokens") or 0)

    async def _read(self, http: httpx.AsyncClient, body: dict, paint: Callable[[], None]) -> None:
        async with http.stream("POST", "/api/chat/stream", json=body,
                               headers={"Accept": "text/event-stream"}, timeout=90) as response:
            if not response.is_success or "text/event-stream" not in response.headers.get("content-type", ""):
                self.state = "failed"
                return
            async for kind, data in frames(response):
                self.apply(kind, data)
                if self.state in ("failed", "recover") or (
                    kind == "turn_complete" and self.state in ("closed", "empty")
                ):
                    return
                if kind in ("token", "approval_required", "hitl", "approval_timeout"):
                    paint()

    async def run(self, client: TerminalClient, *, text: str, model: str, workspace_id: str,
                  paint: Callable[[], None]) -> None:
        body = {"session_id": self.session, "message": text, "client_msg_id": uuid4().hex}
        if model:
            body["model"] = model
        if workspace_id:
            body["workspace_id"] = workspace_id
        path = f"/api/chat/sessions/{quote(self.session, safe='')}"
        http = await client.http_client()
        for attempt in range(2):
            try:
                await self._read(http, body, paint)
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                logger.warning("Terminal stream interrupted (%s)", type(exc).__name__)
            if self.state in ("closed", "empty", "failed"):
                return
            try:
                status = await client.json("GET", path + "/status")
                paused = status.get("paused") is True
                if paused:
                    self.state = "wait"
                    paint()
                    if attempt or not self.turn_id or not self.cursor:
                        return
                if not self.turn_id:
                    # A previous turn's tail must never be attributed to a new send.
                    break
                if not (status.get("generating") or paused) or self.state == "recover" or attempt:
                    history = await client.json("GET", path + "/messages")
                    for row in reversed(history):
                        if row.get("role") == "assistant" and row.get("turn_id") == self.turn_id:
                            if row.get("lifecycle") == "closed" and row.get("content"):
                                self.answer, self.state = row["content"], "closed"
                                return
                            break
                    break
                if not self.cursor:
                    break
                if not paused:
                    self.state = "open"
                body = {"session_id": self.session, "last_event_id": self.cursor}
            except (Unavailable, AttributeError, TypeError):
                if self.state == "wait":
                    return
                break
        self.state = "recover"
