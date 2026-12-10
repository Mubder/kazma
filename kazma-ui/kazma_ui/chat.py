"""Chat routes for the Kazma WebUI.

The graph transport is SSE at ``/api/chat/stream``.
``/ws/chat/{session_id}`` is the Turn Delivery V2 telemetry / cursor bus: it
runs no turn and takes no turn control (AUD-026).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from kazma_core.agent.command_catalog import web_commands

from kazma_ui.session_manager import ChatSession, SessionManager, get_session_manager

if TYPE_CHECKING:
    from kazma_core.agent import KazmaAgent

logger = logging.getLogger(__name__)

__all__ = [
    "create_chat_router",
    "get_or_create_session",
    "list_sessions",
    "router",
]

router = APIRouter(tags=["chat"])

# ── Session management ────────────────────────────────────────────────
#
# Both the WebSocket handler (this module) and the SSE handler
# (sse_chat.py) use the shared SessionManager singleton so a session
# created on one transport is immediately visible to the other.
# See VAL-UX-007 for the contract this satisfies.


def _sessions() -> SessionManager:
    """Return the current shared SessionManager singleton.

    Resolved at call time (not import time) so test resets via
    ``reset_session_manager()`` are immediately reflected.
    """
    return get_session_manager()


def get_or_create_session(session_id: str | None = None) -> ChatSession:
    """Get an existing session or create a new one."""
    return _sessions().get_or_create(session_id)


def list_sessions() -> list[ChatSession]:
    """List all active sessions."""
    return _sessions().list_all()


# ── Routes ────────────────────────────────────────────────────────────


def create_chat_router(agent: KazmaAgent, templates: Jinja2Templates) -> APIRouter:
    """Create the chat router with agent and templates wired in."""

    r = APIRouter(tags=["chat"])

    @r.get("/chat", response_class=HTMLResponse)
    def chat_page(request: Request) -> HTMLResponse:
        """Render the chat page. ``show_thinking``: whether the page draws
        the model's thinking text (``agent.show_thinking``)."""
        from kazma_core.agent.show_thinking import show_thinking

        return templates.TemplateResponse(
            request,
            "chat.html",
            {
                "config": agent.config,
                "command_catalog": web_commands(),
                "show_thinking": show_thinking(),
            },
        )

    # NOTE: Session management endpoints (/api/chat/sessions*) are defined
    # exclusively in sse_chat.py (the active SSE transport). They were
    # previously duplicated here, which caused route-registration ambiguity.
    # Both routers use the same SessionManager singleton anyway.

    return r
