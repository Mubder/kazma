"""Read the person's own chats in the current space.

A Telegram turn could not see a web chat (2026-12-07). This lists the
chats in the space the turn is bound to, and reads one by title or id.
Another space's chat is not here. A chat the person deleted, or chose
not to remember, is not here. The messages are the same cut the past-chat
reader already applies: forgotten turns, words from before a copy, and
system rows stay out. In a shared space only the bound asker's chats are
here. The messages come back fenced as data.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["list_chats", "read_chat", "MESSAGE_CAP", "CHAR_CAP"]

MESSAGE_CAP = 200
CHAR_CAP = 60_000


def _manager():
    from kazma_ui.session_manager import get_session_manager

    return get_session_manager()


def _remembered(key: str, space: str) -> bool:
    if not key:
        return True
    from kazma_core.memory.forget import chat_remembered

    return chat_remembered(key, tenant_id=space)


def _asker_blocked() -> bool:
    """Spaces is on and this work named no account. Nothing is theirs."""
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    return bool(spaces_enforced() and not bound_asker())


def _asker_keeps(session: Any) -> bool:
    """The chat's user rows are the bound asker's.

    No asker, and Spaces off: the install's one operator, as before.
    A user row stamped with someone else is not this person's. Once Spaces
    is enforced, a user row with no author is not theirs either.
    """
    from kazma_core.memory.chat_history import normalize_message
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    if _asker_blocked():
        return False
    asker = bound_asker()
    if not asker:
        return True
    enforced = spaces_enforced()
    for item in list(getattr(session, "messages", None) or []):
        msg = normalize_message(item)
        if msg.get("role") != "user":
            continue
        author = str(msg.get("author") or "")
        if author and author != asker:
            return False
        if enforced and not author:
            return False
    return True


def _visible(session: Any, space: str, manager: Any) -> bool:
    if not _asker_keeps(session):
        return False
    if str(getattr(session, "tenant_id", "") or "") not in ("", space):
        return False
    if manager.chat_deleted(session.session_id, session.thread_id or ""):
        return False
    try:
        if not _remembered(session.session_id, space) or not _remembered(session.thread_id or "", space):
            return False
    except (sqlite3.Error, OSError, RuntimeError):
        logger.warning("[own-chats] the forget ledger could not be read; the chat is left out")
        return False
    return True


def list_chats(manager: Any | None = None) -> list[dict[str, str]]:
    """Title, platform and last message time, newest activity first."""
    from kazma_core.spaces.scope import require_space_id

    if _asker_blocked():
        return []
    manager = manager or _manager()
    space = require_space_id()
    out: list[dict[str, str]] = []
    for session in manager.list_all(include_archived=True, include_empty=True, prune_empty=False):
        if not _visible(session, space, manager):
            continue
        summary = session.to_summary()
        last = ""
        messages = list(getattr(session, "messages", None) or [])
        if messages:
            last = str(messages[-1].get("ts") or "")
        out.append({
            "id": str(session.session_id),
            "title": str(summary.get("title") or ""),
            "platform": str(summary.get("platform") or ""),
            "last_message_at": last or str(getattr(session, "updated_at", "") or ""),
        })
    return out


def _match(chats: list[Any], chat: str) -> Any | None:
    wanted = chat.strip().casefold()
    by_id = [item for item in chats if str(item.session_id) == chat.strip()
             or str(item.thread_id or "") == chat.strip()]
    if len(by_id) == 1:
        return by_id[0]
    titled = [item for item in chats if str(item.title or "").strip().casefold() == wanted]
    if len(titled) == 1:
        return titled[0]
    if len(titled) > 1:
        return titled
    partial = [item for item in chats if wanted and wanted in str(item.title or "").casefold()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        return partial
    return None


def _readable(session: Any, space: str) -> list[Any]:
    """The messages ``transcript_recall`` would keep, as a list.

    The same three cuts, in the same order: forgotten turns (unreadable
    messages become none), words said before this space's copy, then
    system rows. A ledger or copy-list that cannot be read leaves the
    messages out.
    """
    import json

    from kazma_core.memory.forget import forgotten_in_chat
    from kazma_core.memory.transcript_recall import _said_here, _without_system, _without_turns
    from kazma_core.spaces.threads import copied_threads

    blob = json.dumps(list(getattr(session, "messages", None) or []), ensure_ascii=False)
    try:
        _whole, forgotten = forgotten_in_chat(
            space, (str(session.session_id), str(session.thread_id or "")),
        )
    except (sqlite3.Error, OSError, RuntimeError):
        logger.warning("[own-chats] the forget ledger could not be read; the chat's messages are left out")
        return []
    if forgotten:
        blob = _without_turns(blob, forgotten)
    try:
        copied = copied_threads()
    except (sqlite3.Error, OSError, RuntimeError):
        logger.warning("[own-chats] copied chats could not be read; the chat's messages are left out")
        return []
    since = copied.get(str(session.thread_id or "") or str(session.session_id))
    if since is not None:
        blob = _said_here(blob, since)
    blob = _without_system(blob)
    if not blob:
        return []
    try:
        items = json.loads(blob)
    except (TypeError, ValueError):
        return []
    return items if isinstance(items, list) else []


def read_chat(chat: str, manager: Any | None = None) -> dict[str, Any]:
    """One chat's messages, oldest first, newest last, bounded."""
    from kazma_core.spaces.scope import require_space_id

    if _asker_blocked():
        return {"ok": False, "error": f"No chat titled or id {chat!r} in this space."}
    manager = manager or _manager()
    space = require_space_id()
    visible = [
        session for session in manager.list_all(include_archived=True, include_empty=True, prune_empty=False)
        if _visible(session, space, manager)
    ]
    found = _match(visible, chat)
    if isinstance(found, list):
        names = ", ".join(str(item.title or item.session_id) for item in found[:8])
        return {"ok": False, "error": f"More than one chat matches {chat!r}: {names}"}
    if found is None:
        return {"ok": False, "error": f"No chat titled or id {chat!r} in this space."}
    messages = _readable(found, space)
    cut_messages = len(messages) > MESSAGE_CAP
    chosen = messages[-MESSAGE_CAP:]
    rendered = [
        f"{message.get('role', '')}: {message.get('content', '')}" for message in chosen
    ]
    text = "\n".join(rendered)
    cut_chars = len(text) > CHAR_CAP
    if cut_chars:
        # Keep the newest end.
        text = text[-CHAR_CAP:]
        text = text.split("\n", 1)[-1] if "\n" in text else text
    note = ""
    if cut_messages or cut_chars:
        note = (
            f"Cut to the newest {MESSAGE_CAP} messages and {CHAR_CAP} characters."
            if cut_messages or cut_chars else ""
        )
    return {
        "ok": True,
        "id": str(found.session_id),
        "title": str(found.title or ""),
        "platform": str(found.to_summary().get("platform") or ""),
        "text": text,
        "cut": bool(note),
        "note": note,
    }
