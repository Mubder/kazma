"""Is this thread the caller's? One answer for every route that takes a thread.

A thread belongs to a tenant when a web session of that tenant is bound to it
(``SessionManager.get_by_thread_id``). Gateway threads get such a session too
(``sessions.directory._ensure_web_row``), so Telegram and Discord threads count
for the operator who owns them.

The HITL approval route has checked this since audit M7, failing CLOSED when the
session store errors. The routes around it did not: the replay reads and
deletes, and the chat stop/steer/abort controls, acted on any thread id they
were handed (audit 2026-09-22) — abort even wrote an abort marker into the
graph state of a thread that was not the caller's. Each route used to resolve
and check (or not check) ownership in its own copy of the code; this module is
the copy. ``tests/test_thread_route_policy.py`` makes every thread-taking route
declare which rule it follows.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Iterable
from typing import Any

from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

__all__ = [
    "OwnershipUnknown",
    "caller_chat",
    "chats_by_thread",
    "not_callers_chat",
    "owned_threads",
    "owned_threads_async",
    "refused_chat",
    "require_thread_owned",
    "resolve_caller_thread",
]


def _store(store: Any = None) -> Any:
    if store is not None:
        return store
    from kazma_ui.session_manager import get_session_manager

    return get_session_manager()


def chats_by_thread(*, store: Any = None) -> dict[str, dict[str, Any]]:
    """Every chat of the current tenant -- archived and empty ones included --
    as its summary, keyed by its thread.

    Blocking store reads: callers run it in a thread. A store that only
    answers thread lookups (no chat list) yields nothing, so a page falls
    back to the bare thread id. The Dashboard's session table and the
    Replay page's chat picker both name a thread by this: the picker used
    to list 131 raw ids on the live install (2026-09-28).
    """
    sessions = _store(store)
    list_all = getattr(sessions, "list_all", None)
    if list_all is None:
        return {}
    chats: dict[str, dict[str, Any]] = {}
    for session in list_all(include_archived=True, include_empty=True, prune_empty=False):
        summary = session.to_summary()
        chats.setdefault(str(summary.get("thread_id") or ""), summary)
    return chats


def owned_threads(thread_ids: Iterable[str], *, store: Any = None) -> list[str] | None:
    """The given threads the current tenant owns, in order; ``None`` if unknown.

    ``None`` means the check itself failed. Every caller denies on it.
    """
    try:
        sessions = _store(store)
        return [t for t in thread_ids if t and sessions.get_by_thread_id(t) is not None
                and sessions.thread_is_exclusive(t)]
    except Exception:
        logger.warning("[ownership] thread ownership check failed — denying", exc_info=True)
        return None


async def owned_threads_async(
    thread_ids: Iterable[str], *, store: Any = None
) -> list[str] | None:
    """:func:`owned_threads` off the event loop (it may query the session DB).

    ``asyncio.to_thread`` copies the context, so the request's tenant travels.
    """
    return await asyncio.to_thread(owned_threads, list(thread_ids), store=store)


async def require_thread_owned(thread_id: str, *, store: Any = None) -> JSONResponse | None:
    """``None`` if the caller owns *thread_id*; else the response to return.

    404 for a thread that is not the caller's (the same answer as one that does
    not exist), 403 when ownership cannot be established.
    """
    owned = await owned_threads_async([thread_id], store=store)
    if owned is None:
        return JSONResponse({"error": "ownership check failed"}, status_code=403)
    if not owned:
        logger.warning("[ownership] thread not owned by current tenant: %s", thread_id)
        return JSONResponse({"error": "not found"}, status_code=404)
    return None


class OwnershipUnknown(RuntimeError):
    """The chat store could not be asked whose a chat is (it raised)."""


def _owned_or_unknown(thread_id: str, *, store: Any, strict: bool) -> bool:
    """:func:`owned_threads` for one thread; a failed check denies, or with
    *strict* raises :class:`OwnershipUnknown`."""
    owned = owned_threads([thread_id], store=store)
    if owned is None and strict:
        raise OwnershipUnknown("the chat store could not be read")
    return bool(owned)


def _caller_thread(
    session_id: str, thread_id: str = "", *, store: Any = None, strict: bool = False,
) -> str:
    """The thread a request may act on, or ``""`` if none is the caller's.

    An explicit ``thread_id`` must be owned. Otherwise ``session_id`` is looked
    up in the caller's tenant. A session the tenant does not have used to fall
    back to treating the raw id as a thread id — unchecked — which is how
    ``/api/chat/abort`` could write into any thread it was handed. That
    fallback remains only for an id that is itself an owned thread (a session
    whose thread id doubles as its session id).

    A store that cannot be read denies: ``""``, the answer for a chat that is
    not the caller's. With *strict* it raises :class:`OwnershipUnknown`
    instead, for a route whose answer to "not the caller's" is not a refusal
    (the capacity bar answers a draft), so an outage is never read as that.

    Blocking (the session store); :func:`resolve_caller_thread` is the same
    answer off the event loop.
    """
    thread_id = (thread_id or "").strip()
    session_id = (session_id or "").strip()
    if thread_id:
        return thread_id if _owned_or_unknown(thread_id, store=store, strict=strict) else ""
    if not session_id:
        return ""
    try:
        sessions = _store(store)
        session = sessions.get(session_id)
        thread = (session.thread_id or session_id) if session is not None else ""
        resolved = thread if thread and sessions.thread_is_exclusive(thread) else ""
    except Exception as exc:
        logger.warning("[ownership] session lookup failed — denying", exc_info=True)
        if strict:
            raise OwnershipUnknown("the chat store could not be read") from exc
        return ""
    if resolved:
        return resolved
    return session_id if _owned_or_unknown(session_id, store=store, strict=strict) else ""


def caller_chat(chat_id: str, *, store: Any = None) -> bool:
    """Whether the chat *chat_id* (its session or thread id) is the caller's
    to act on: a chat of the caller's session store (:func:`_caller_thread`),
    or a thread whose record puts it in the caller's space
    (``spaces.threads``: recorded, and :func:`~kazma_core.spaces.threads.thread_refusal`
    does not refuse it). An id with neither answer is not the caller's.
    Whose chat it is inside a shared space (its opener, the space's owner)
    is the route's next question (``memory.speakers``). Blocking; a store
    that cannot be read denies."""
    if _caller_thread(chat_id, store=store):
        return True
    from kazma_core.spaces import threads

    try:
        return bool(chat_id) and threads.recorded_home(chat_id)[1] and threads.thread_refusal(chat_id) is None
    except (sqlite3.Error, OSError):
        logger.warning("[ownership] thread record lookup failed — denying", exc_info=True)
        return False


def not_callers_chat() -> JSONResponse:
    """The answer for a chat that is not the caller's: the same as one that
    does not exist -- 404, a code, and a line in the reader's language --
    and nothing of the chat it was asked about, not even its id. It carries
    both the ``ok`` and the ``status`` shape: the pages read one or the other."""
    from kazma_ui.i18n import current_language, t

    return JSONResponse(
        {"ok": False, "status": "error", "error": "not_found", "code": "not_found",
         "message": t("chat.chat_not_found", current_language())},
        status_code=404,
    )


def refused_chat(chat_id: str, *, store: Any = None) -> JSONResponse | None:
    """:func:`not_callers_chat` when the chat *chat_id* is not the caller's
    (:func:`caller_chat`), else None: the first question of a route that
    changes a whole chat in the caller's own chat store -- rename, pin,
    archive (2026-12-10). Until then they answered another space's chat id
    with 200 and an English line, and only the store's partition kept the
    chat out of reach.

    Asked once the install enforces Spaces. Before, the chat store a request
    reads is its tenant's alone, so an id it does not hold changes nothing,
    and the routes answer it as they always have. Blocking: callers run it
    in a thread."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or caller_chat(chat_id, store=store):
        return None
    return not_callers_chat()


async def resolve_caller_thread(
    session_id: str, thread_id: str, *, store: Any = None, strict: bool = False,
) -> str:
    """:func:`_caller_thread` off the event loop (it may query the session DB).

    ``asyncio.to_thread`` copies the context, so the request's tenant travels.
    *strict*: a store that cannot be read raises :class:`OwnershipUnknown`.
    """
    return await asyncio.to_thread(_caller_thread, session_id, thread_id, store=store, strict=strict)
