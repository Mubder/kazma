"""Generic message dispatch — platform-agnostic send_message tool.

Provides a backend registry so any platform adapter can register its
send handler. The Brain calls send_message(target_id, text) without
knowing which platform handles delivery.

Usage:
    from kazma_core.tools.send_message import send_message, register_message_backend

    # Register a backend (done by adapters at startup)
    register_message_backend("telegram", my_telegram_send_func)

    # Send (Brain calls this — platform-agnostic)
    result = await send_message("telegram:12345", "Hello!")
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Callable
from typing import Any, Literal

__all__ = [
    "SendResult",
    "register_message_backend",
    "send_message",
    "send_failed",
    "get_current_delivery_target",
    "set_current_delivery_target",
    "reset_current_delivery_target",
    "get_current_platform",
    "set_current_platform",
    "reset_current_platform",
    "is_valid_delivery_target",
    "operator_telegram_target",
    "resolve_delivery_target",
    "web_gateway_block",
]

logger = logging.getLogger(__name__)

_message_backends: dict[str, Callable] = {}


# ══════════════════════════════════════════════════════════════════════════
# Current delivery target ContextVar
# ══════════════════════════════════════════════════════════════════════════
# Mirrors safety/hitl.py::_current_thread_id. Holds the platform-prefixed
# delivery target (e.g. "telegram:<chat_id>") of the conversation that is
# *currently* executing, so tools (notably schedule_task) can capture it for
# later async delivery (cron reminders) without leaking the raw chat_id into
# graph state — preserving the platform-isolation invariant (AGENTS.md §2).
#
# Like _current_thread_id, this is bound at two layers:
#   1. Transport layer (gateway handler entry) — best-effort.
#   2. Tool-worker node (graph_builder.py) — authoritative, re-set from the
#      state's `_gateway` routing block on every iteration, because ContextVars
#      set at the transport layer do not reliably cross into LangGraph node
#      execution (see the existing note + _current_thread_id fallback).
_current_delivery_target: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_current_delivery_target", default=None
)


def set_current_delivery_target(
    target: str | None,
) -> contextvars.Token[str | None]:
    """Bind the current delivery target for this async context.

    Args:
        target: Platform-prefixed target (e.g. "telegram:12345"), or None.

    Returns:
        Token to pass to :func:`reset_current_delivery_target`.
    """
    return _current_delivery_target.set(target)


def reset_current_delivery_target(
    token: contextvars.Token[str | None],
) -> None:
    """Restore the prior delivery-target ContextVar value."""
    _current_delivery_target.reset(token)


def get_current_delivery_target() -> str | None:
    """Return the platform-prefixed delivery target of the running turn, if any.

    Returns None when no conversation is active (e.g. headless cron execution).
    """
    return _current_delivery_target.get()


# The conversation's own platform ("web", "telegram", ...), bound beside the
# delivery target from the same ``_gateway`` block. They differ on the web:
# a web turn's delivery target is the operator's Telegram (where a reminder
# booked there rings, see ``web_gateway_block``), but a file asked for in the
# web chat belongs in the web chat -- ``send_file`` read the delivery target
# alone and sent it to Telegram (2026-09-28).
_current_platform: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_current_platform", default=None
)


def set_current_platform(platform: str | None) -> contextvars.Token[str | None]:
    """Bind the running conversation's platform; returns the reset token."""
    return _current_platform.set((platform or "").strip().lower() or None)


def reset_current_platform(token: contextvars.Token[str | None]) -> None:
    """Restore the prior platform binding."""
    _current_platform.reset(token)


def get_current_platform() -> str | None:
    """The running conversation's platform, or None outside a conversation."""
    return _current_platform.get()


def is_valid_delivery_target(target: str | None) -> bool:
    """True for a well-formed ``platform:id`` address (not a bare thread UUID)."""
    t = str(target or "").strip()
    if not t or ":" not in t or t.endswith(":"):
        return False
    plat, ident = t.split(":", 1)
    return bool(plat.strip()) and bool(ident.strip())


def operator_telegram_target() -> str:
    """The operator's Telegram chat from ConfigStore, or ``""``.

    Web-booked reminders have no inbound ``telegram:<chat_id>``. Lifecycle
    notifications already use ``connectors.telegram.swarm_chat_id`` (else
    the first allowed user). Same address so a reminder booked in the
    Web UI actually rings Telegram instead of being stored targetless.
    """
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        tg_id = store.get("connectors.telegram.swarm_chat_id")
        if not tg_id:
            allowed = store.get("connectors.telegram.allowed_users")
            if isinstance(allowed, str):
                allowed = [u.strip() for u in allowed.replace(",", " ").split() if u.strip()]
            elif not isinstance(allowed, list):
                allowed = []
            if allowed:
                tg_id = str(allowed[0])
        tg_id = str(tg_id or "").strip()
        if tg_id:
            return f"telegram:{tg_id}"
    except Exception:
        pass
    return ""


def resolve_delivery_target() -> str:
    """Best delivery address for a reminder booked on this turn.

    Order: live ContextVar (gateway/Telegram chat) → cron-parent job →
    the person's own address (:func:`own_address`). Empty means the booking
    must fail closed rather than persist ``target=(none)`` and drop the
    fire-time alert.
    """
    cur = str(get_current_delivery_target() or "").strip()
    if is_valid_delivery_target(cur):
        return cur
    try:
        from kazma_core.cron.scheduler import get_cron_parent

        parent = get_cron_parent()
        if parent:
            inherited = str(parent.get("delivery_target") or "").strip()
            if is_valid_delivery_target(inherited):
                return inherited
    except Exception:
        pass
    return own_address()


def own_address() -> str:
    """The chat-app address of the person the work is for, where a reminder
    or a notice of theirs goes when no chat asked (a web turn, the Scheduled
    page). Before Spaces: the operator's Telegram, as always. Once Spaces is
    enforced (S3-05): the bound person's own linked chat
    (``chat_links.address_of``) -- the owner's falls back to the operator's
    Telegram -- and "" for anyone with none, or for work that names no
    person: never the owner's address for someone else. Blocking."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bound_asker, spaces_enforced

    if not spaces_enforced():
        return operator_telegram_target()
    person = bound_asker() or ""
    if not person:
        return ""
    from kazma_core.spaces.chat_links import address_of
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        found = address_of(person)
    except IdentityUnavailable:
        logger.warning("[send_message] whose address this is cannot be read; nothing is stamped")
        return ""
    if found:
        return found
    return operator_telegram_target() if person == OWNER_ACCOUNT_ID else ""


def web_gateway_block(thread_id: str) -> dict[str, str]:
    """Internal ``_gateway`` routing block for Web SSE/WS turns.

    Web has no inbound ``telegram:<chat_id>``. Stamp the person's own
    chat-app address (:func:`own_address`: before Spaces the operator's
    Telegram, the one lifecycle notifications use; once enforced, the
    asker's linked chat, never the owner's for anyone else) so
    ``schedule_task`` captures a deliverable target. ``platform`` stays
    ``web`` — the conversation is the Web UI; only the reminder alert goes
    to the chat app. Does not put a raw ``chat_id`` on SupervisorState
    (AGENTS.md §2).
    """
    return {
        "thread_id": str(thread_id or ""),
        "display_name": "web",
        "platform": "web",
        "delivery_target": resolve_delivery_target(),
    }


class SendResult(str):
    """A delivery receipt, also readable by existing text tools and plugins.

    Only a definite refusal permits another attempt. Keep the distinction
    even when a plugin passes the receipt through as plain text.
    """

    @classmethod
    def from_backend(cls, answer: object, target: str, text: str) -> SendResult:
        """Normalize an explicit legacy acknowledgement at the delivery boundary."""
        if not isinstance(answer, str):
            return cls.uncertain(text)
        if answer == "ok":
            return cls.sent(target)
        receipt = cls(answer)
        if receipt.outcome == "unknown" and not receipt.startswith("Error: [unknown]"):
            return cls.uncertain(text)
        return receipt

    @classmethod
    def sent(cls, target: str) -> SendResult:
        return cls(f"sent:{target}")

    @classmethod
    def refused(cls, reason: str) -> SendResult:
        return cls(f"Error: {reason}")

    @classmethod
    def uncertain(cls, text: str, *, partial: bool = False) -> SendResult:
        from kazma_core.language_lock import in_their_language

        if partial:
            return cls("Error: [partial] " + in_their_language(
                text, "Only part of the message was confirmed. Check the chat. Do not resend.",
                "تأكّد وصول جزء من الرسالة فقط. تحقّق من المحادثة ولا تُعِد الإرسال.",
            ))
        return cls("Error: [unknown] " + in_their_language(
            text, "Delivery is uncertain. Check the chat. Do not resend.",
            "وصول الرسالة غير مؤكد. تحقّق من المحادثة ولا تُعِد الإرسال.",
        ))

    @property
    def outcome(self) -> Literal["sent", "not_sent", "partial", "unknown"]:
        if self.startswith("sent:") and self[5:].strip():
            return "sent"
        if self.startswith("Error: [partial]"):
            return "partial"
        if self.startswith("Error: [unknown]") or not self.startswith("Error:"):
            return "unknown"
        return "not_sent"

    @property
    def unconfirmed(self) -> bool:
        return self.outcome in ("unknown", "partial")


def register_message_backend(name: str, handler: Callable) -> None:
    """Register a platform send handler.

    Args:
        name:    Backend identifier (e.g. "telegram", "discord").
        handler: Async callable(target_id: str, text: str, **kwargs) -> str.
                 The **kwargs allow passing attachments= for file delivery
                 without breaking text-only callers.
    """
    _message_backends[name] = handler


async def send_message(target_id: str, text: str, *, backend: str = "telegram", **kwargs: Any) -> SendResult:
    """Send a message through the specified backend.

    Args:
        target_id: Platform-prefixed target (e.g. "telegram:12345").
        text:      Message body.
        backend:   Which registered backend to use (default "telegram").
        **kwargs:  Passed through to the backend handler (e.g. attachments=).

    Returns:
        ``sent:<target>`` when the platform took the message, else an
        ``Error: ...`` string (no backend, or the platform did not take it).
        Read it with :func:`send_failed`.
    """
    handler = _message_backends.get(backend)
    if handler is None:
        return SendResult.refused(f"no backend '{backend}'")
    result = await handler(target_id, text, **kwargs)
    return SendResult.from_backend(result, target_id, text)


def send_failed(result: object) -> bool:
    """Whether delivery is unconfirmed. Never use this alone to decide to retry.

    Backends answer ``sent:<target>`` or ``Error: ...``. The gateway's backend
    answered "sent" whatever the platform said until 2026-10-02, and the
    reminder delivery, the scheduled-post notice and the cron denial notice
    did not read the answer at all: a refused send was logged as delivered.
    Every caller reads it now (``tests/test_send_results_read.py``).
    """
    return SendResult(result).outcome != "sent"


#: Telegram's limit for a document a bot sends.
_MAX_FILE_BYTES = 50 * 1024 * 1024


def _file_attachment(file_path: str) -> dict[str, Any] | str:
    """The attachment for *file_path*, or the error to answer with.

    Resolves the path against the active workspace (a store read) and reads
    up to 50 MB: run in a thread.
    """
    import mimetypes

    from kazma_core.store_registry import is_kazma_store, store_refusal
    from kazma_core.workspace.binding import resolve_tool_path

    p = resolve_tool_path(file_path)
    if is_kazma_store(p):
        # send_file checks first; this holds for any other caller.
        return f"Error: {store_refusal(p, door='a chat attachment')}"
    if not p.exists():
        return f"Error: file not found: {file_path}"
    if not p.is_file():
        return f"Error: not a file: {file_path}"
    size = p.stat().st_size
    if size > _MAX_FILE_BYTES:
        return f"Error: file too large ({size // 1024 // 1024} MB; max 50 MB)"
    mime, _ = mimetypes.guess_type(str(p))
    return {
        "kind": "file",
        "filename": p.name,
        "mime": mime or "application/octet-stream",
        "data": p.read_bytes(),
    }


async def send_file_message(
    target_id: str,
    text: str,
    *,
    file_path: str,
    backend: str = "telegram",
) -> str:
    """Send a file attachment through the specified backend.

    Reads the file at ``file_path``, wraps it as an attachment, and dispatches
    via the backend handler's ``attachments=`` kwarg. The backend (registered
    by the gateway) constructs the platform-native send-document call.

    Args:
        target_id: Platform-prefixed target (e.g. "telegram:12345").
        text:      Accompanying message text (caption).
        file_path: Absolute or workspace-relative path to the file.
        backend:   Which registered backend to use (default "telegram").

    Returns:
        Backend response string, or error message.
    """
    # The workspace lookup and the file read ran on the event loop until
    # 2026-10-02 -- up to 50 MB read on the loop that serves every chat.
    attachment = await asyncio.to_thread(_file_attachment, file_path)
    if isinstance(attachment, str):
        return attachment
    return await send_message(target_id, text, backend=backend, attachments=[attachment])
