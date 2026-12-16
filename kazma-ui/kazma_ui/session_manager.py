"""Unified session store shared by WebSocket and SSE transports.

Both ``chat.py`` (WebSocket) and ``sse_chat.py`` (SSE) historically
maintained their own module-level ``_sessions`` dict, so a session
created via one transport was invisible to the other.  This module
provides a single :class:`SessionManager` that both transports read
from and write to, backed by one process-wide instance returned by
:func:`get_session_manager`.

The :class:`ChatSession` dataclass is also re-exported here so callers
can import it from one canonical location.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import json
import logging
import os
import sqlite3
import sys
import threading
import time
import uuid
import contextlib
import dataclasses
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, Iterator

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.safety.card_notes import (
    CHAT_NOTES_AS_REFERENCES_KEY,
    CHAT_NOTES_AS_REFERENCES_VERSION,
    RETIRED_CHAT_NOTES_MARK,
)
from kazma_core.db.pg_helpers import is_space_refusal
from kazma_core.spaces import threads
from kazma_core.spaces.row_work import install_statements, statements_of
from kazma_core.spaces.scope import OWNER_SPACE_ID, require_space_id

logger = logging.getLogger(__name__)


def _space() -> str:
    """The space this request or task is in: the chat store's partition
    (Spaces S1-08). A bound scope or tenant is that space. With nothing
    bound it is the owner's while the install does not enforce Spaces (one
    operator, as before) and a refusal once it does: a chat is never read or
    written for "whoever"."""
    return require_space_id()

def _paths_data_dir():
    """``paths.data_dir()``, imported lazily (honours KAZMA_DATA_DIR)."""
    from kazma_core.paths import data_dir

    return data_dir()


__all__ = [
    "ChatDeleted",
    "ChatSession",
    "MAX_SESSIONS",
    "MAX_MESSAGES_PER_SESSION",
    "SessionManager",
    "get_session_manager",
    "peek_session_manager",
    "reset_session_manager",
    "set_session_manager",
]

# Maximum number of sessions retained in memory.  When exceeded the
# least-recently-used entry is evicted (LRU via OrderedDict).
MAX_SESSIONS = 10_000

# Maximum messages per session to prevent unbounded memory growth.
MAX_MESSAGES_PER_SESSION = 200

# Empty non-gateway web shells older than this are deleted on list (connect
# used to create durable 0-msg rows; GC cleans the backlog + stragglers).
EMPTY_WEB_SESSION_GC_SECONDS = 10 * 60

#: How often a session LIST re-reads the database and prunes, per tenant
#: (2026-11, FA-278). Every list did both -- the database read loads every
#: session's messages -- and ten pages polling at once queued behind each
#: other: 0.27 s alone, 1.3 s at ten readers, 8.3 s at sixty, on the live
#: install. A session this process writes is in the cache at once; this is
#: how soon one written elsewhere (another replica, a script) is listed.
LIST_REFRESH_SECONDS = 10.0

#: How many of the chats deleted in this process are remembered, newest last
#: (:meth:`SessionManager.chat_deleted`).
DELETED_CHATS_KEPT = 10_000


class ChatDeleted(KeyError):
    """The chat was deleted in this process, or is leaving for another space.
    A write that was still on its way -- a closing turn's reply, a message
    being sent, a tab left open, a voice utterance, a rename -- never brings
    it back."""


#: The order in which chats are read from a store (or made) and spaces arrive,
#: in this process.
_order = itertools.count(1)


@dataclass
class ChatSession:
    """A chat session with message history.

    Originally defined in ``chat.py``; moved here so both transports
    share the same canonical data model.
    """

    session_id: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = ""
    total_cost: float = 0.0
    total_tokens: int = 0
    # None, not a space id: ``put`` resolves this as the session's own
    # space, else the space this work is in (``_space``), which is what
    # ``get`` resolves. A truthy value here made put ALWAYS win with the
    # owner's space for any caller that did not pass one, so with another
    # space bound a session was written to the owner's and read from the
    # bound one -- present in both the cache and the database, invisible to
    # the very next lookup. None lets an unset space fall through to the
    # bound one. Callers that know the space still pass it and still win.
    tenant_id: str | None = None
    thread_id: str = ""
    updated_at: str = ""
    title: str = ""
    archived: bool = False
    pinned: bool = False

    def __post_init__(self) -> None:
        # When this copy was read or made; a copy of it keeps it. No field:
        # it is never stored.
        self._made = next(_order)
        now = datetime.now(UTC).isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def add_message(
        self,
        role: str,
        content: str,
        *,
        model: str | None = None,
        activity: list[dict[str, Any]] | None = None,
        **extra: Any,
    ) -> None:
        """Append a message dict to message history and update timestamp.

        Optional *model* stamps which LLM produced an assistant reply (for UI
        meta + reload). *activity* stores CoT/workbench rows. Extra kwargs are
        merged onto the message dict (best-effort, string/JSON-serializable).
        """
        if not content:
            return
        # Deduplicate consecutive identical messages
        if self.messages and self.messages[-1].get("role") == role and self.messages[-1].get("content") == content:
            return
        now = datetime.now(UTC).isoformat()
        msg: dict[str, Any] = {"role": role, "content": content, "ts": now}
        if model:
            msg["model"] = str(model)
        if activity:
            msg["activity"] = list(activity)
        for k, v in extra.items():
            if v is not None and k not in msg:
                msg[k] = v
        self.messages.append(msg)
        self.trim_messages()
        self.updated_at = now

    def to_summary(self) -> dict[str, Any]:
        """Return a serializable summary used by the session-list API."""
        platform = "web"
        sid = self.session_id or ""
        t_low = (self.title or "").lower()
        if sid.startswith("gw-telegram") or "telegram" in t_low:
            platform = "telegram"
        elif sid.startswith("gw-discord") or "discord" in t_low:
            platform = "discord"
        elif sid.startswith("gw-slack") or "slack" in t_low:
            platform = "slack"
        elif sid.startswith("gw-"):
            platform = "gateway"

        return {
            "session_id": self.session_id,
            "platform": platform,
            "message_count": len(self.messages),
            "created_at": self.created_at,
            "updated_at": self.updated_at or self.created_at,
            # A chat nothing was asked in yet (only commands) has no name of
            # its own: the list says so in the reader's language, and
            # ``untitled`` tells the page its first message may name it.
            "title": self.title or _unnamed_chat(platform),
            "untitled": not self.title,
            "archived": bool(self.archived),
            "pinned": bool(self.pinned),
            "total_cost": self.total_cost,
            "total_tokens": self.total_tokens,
            "thread_id": self.thread_id or self.session_id,
        }

    def auto_title(self) -> str:
        """Derive a human-readable title from the first user message.

        A slash command is an instruction to Kazma, not what the chat is
        about: pressing Long in a new chat named it "/long on". Until
        something is asked the chat has no title ("")."""
        from kazma_core.agent.command_catalog import command_name

        for msg in self.messages:
            if msg.get("role") != "user":
                continue
            content = msg.get("content")
            if isinstance(content, list):
                content = " ".join(
                    b.get("text", "") for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
            text = str(content or "").strip().replace("\n", " ")
            # Skip Soul / inject fences that were ever stored as role=user
            if "<kazma:data" in text and "untrusted" in text:
                continue
            if "[SelfImprovement]" in text and "BEGIN OBSERVATION" in text:
                continue
            if not text or command_name(text):
                continue
            return text[:60] + ("\u2026" if len(text) > 60 else "")
        return ""

    def trim_messages(self, max_messages: int = MAX_MESSAGES_PER_SESSION) -> None:
        """Cap the message history to prevent unbounded memory growth."""
        if len(self.messages) > max_messages:
            self.messages = self.messages[-max_messages:]


def _unnamed_chat(platform: str) -> str:
    """What a list calls a chat with no title."""
    if platform != "web":
        return f"{platform.capitalize()} Session"
    from kazma_ui.i18n import current_language, t

    return t("chat.untitled_chat", lang=current_language())


class SessionManager:
    """SQLite-backed session store shared across transports with LRU cache.

    Both WebSocket and SSE handlers obtain the singleton via
    :func:`get_session_manager` so a session created on one transport
    is immediately visible to the other.

    The store is bounded by :data:`MAX_SESSIONS` per tenant. When the limit is
    exceeded the least-recently-used session for the tenant is evicted from
    both the in-memory cache and SQLite database.
    """

    def __init__(
        self,
        max_sessions: int = MAX_SESSIONS,
        db_path: str = ":memory:",
        spool_path: str | None = None,
        *,
        backend: str | None = None,
    ) -> None:
        """*backend*: ``"sqlite"`` keeps the chats in the file at *db_path*
        whatever the address says (a caller that names its own store: a
        test's world, which the Postgres job runs with ``KAZMA_DATABASE_URL``
        set); None is as set up: Postgres when the address names one."""
        if backend not in (None, "sqlite"):
            raise ValueError(f"a chat store is Postgres (as set up) or sqlite, not {backend!r}")
        self._max_sessions = max_sessions
        self._sessions: OrderedDict[str, ChatSession] = OrderedDict()
        self.db_path = db_path
        # Saves the primary store refuses land here instead of living only
        # in memory (see session_spool.py). Opened before the first load so
        # every read overlays it.
        from kazma_ui.session_spool import SessionSpool, spool_path_for

        self._spool: SessionSpool | None
        try:
            self._spool = SessionSpool(spool_path or spool_path_for(db_path))
        except (sqlite3.Error, OSError):
            logger.exception(
                "[SessionManager] session spool unavailable; a refused save "
                "will live only in memory until it succeeds"
            )
            self._spool = None
        # Guard OrderedDict + sqlite across threadpool/async (audit M15)
        self._lock = threading.RLock()
        # Chats the store's limit evicted under ``_lock``, whose runs end once
        # it is released (``_locked``, ``_end_evicted``): an end of the same
        # thread may be writing this store, so ending them under the lock froze
        # every save for the end's wait (review of 974f2ae85, N1).
        self._evicted: list[tuple[ChatSession | None, str]] = []
        # A list's database read and prunes: one caller at a time, at most
        # every LIST_REFRESH_SECONDS per tenant (FA-278).
        self._list_refresh_lock = threading.Lock()
        self._list_refreshed_at: dict[str, float] = {}
        self._list_refreshing = threading.local()
        # T4: per-session mutation locks so read-modify-write sequences from
        # concurrent persist paths (live stream, detached done_callback,
        # /reset) never interleave on the same ChatSession.
        self._mutation_locks: dict[str, threading.Lock] = {}
        # The chats deleted in this process by the person's delete or a move
        # to another space -- never by a prune -- by (space, session id),
        # bounded: nothing written late re-creates one. Their threads end too
        # (``kazma_core.spaces.threads.end_thread``). Its own lock, never held
        # over I/O: whether a chat was deleted is asked on the event loop, and
        # ``_lock`` is held over a save (Postgres riding out an outage).
        self._deleted: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._deleted_lock = threading.Lock()
        # The spaces erased in this process, with every chat they held.
        self._erased: set[str] = set()
        # space -> when it was brought in (``_order``): a copy of one of its
        # chats made before is of the space that was erased.
        self._arrived: dict[str, int] = {}
        self._pg = False
        self._conn: sqlite3.Connection | None = None

        try:
            from kazma_core.db.pg_helpers import use_postgres

            self._pg = backend is None and use_postgres() and db_path != ":memory:"
        except Exception:
            self._pg = False

        if self._pg:
            from kazma_core.db.pg_helpers import get_pool

            get_pool()  # ensure schema
            logger.info("[SessionManager] using Postgres backend (kazma_chat_sessions)")
        else:
            # If not using in-memory, ensure database directory exists
            if self.db_path != ":memory:":
                from pathlib import Path
                Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

            # Open SQLite connection with check_same_thread=False
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            apply_sqlite_pragmas(self._conn)
            try:
                self._conn.execute("PRAGMA synchronous=NORMAL")
                self._conn.execute("PRAGMA wal_autocheckpoint=100")
            except sqlite3.Error:
                logger.debug("[SessionManager] pragma tuning skipped", exc_info=True)

        # Create schemas and load sessions
        with self._lock:
            if not self._pg:
                self._create_tables()
            # Cap warm cache: load newest N only (full history still on disk)
            self._load_all_from_db(limit=min(max_sessions, 2000))
            self._drain_spool()
        logger.info(
            "[SessionManager] Loaded %d sessions from %s",
            len(self._sessions),
            "postgres" if self._pg else self.db_path,
        )

    def _create_tables(self) -> None:
        """Create the sessions table if it does not exist, then migrate."""
        if self._pg or self._conn is None:
            return
        with self._conn:
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    tenant_id TEXT,
                    session_id TEXT,
                    messages TEXT,
                    created_at TEXT,
                    total_cost REAL,
                    total_tokens INTEGER,
                    thread_id TEXT,
                    PRIMARY KEY (tenant_id, session_id)
                )
            """)
            # ── In-place migrations for existing DBs ──
            from kazma_core.db.sqlite_columns import add_missing_columns

            add_missing_columns(
                self._conn,
                "sessions",
                (
                    ("updated_at", "TEXT DEFAULT ''"),
                    ("title", "TEXT DEFAULT ''"),
                    ("archived", "INTEGER DEFAULT 0"),
                    ("pinned", "INTEGER DEFAULT 0"),
                ),
            )

    def _session_from_row(
        self,
        tenant_id: Any,
        session_id: Any,
        messages_raw: Any,
        created_at: Any,
        total_cost: Any,
        total_tokens: Any,
        thread_id: Any,
        updated_at: Any,
        title: Any,
        archived: Any,
        pinned: Any = None,
    ) -> ChatSession:
        if isinstance(messages_raw, (list, dict)):
            messages = messages_raw if isinstance(messages_raw, list) else []
        else:
            try:
                messages = json.loads(messages_raw) if messages_raw else []
            except Exception:
                messages = []
        session = ChatSession(
            session_id=str(session_id),
            messages=messages,
            created_at=created_at or "",
            total_cost=float(total_cost or 0.0),
            total_tokens=int(total_tokens or 0),
            tenant_id=str(tenant_id or OWNER_SPACE_ID),
            thread_id=thread_id or "",
            updated_at=updated_at or "",
            title=title or "",
            archived=bool(archived),
            pinned=bool(pinned),
        )
        # Every read of the primary store passes through here, so this is
        # the one place a spooled save is laid over what the primary has.
        return self._with_spool(session)

    # ── Spool (saves the primary store refused) ─────────────────────

    @staticmethod
    def _session_from_payload(payload: dict[str, Any]) -> ChatSession:
        names = {f.name for f in dataclasses.fields(ChatSession)}
        kwargs = {k: v for k, v in payload.items() if k in names}
        if not isinstance(kwargs.get("messages"), list):
            kwargs["messages"] = []
        return ChatSession(**kwargs)

    def _with_spool(self, session: ChatSession) -> ChatSession:
        spool = self._spool
        tenant_id = session.tenant_id or OWNER_SPACE_ID
        if spool is None or not spool.has(tenant_id, session.session_id):
            return session
        spooled = spool.get(tenant_id, session.session_id)
        if spooled is None:
            return session
        from kazma_ui.session_spool import merge_spooled

        return self._session_from_payload(
            merge_spooled(dataclasses.asdict(session), spooled)
        )

    def _spooled_only(self, tenant_id: str, session_id: str) -> ChatSession | None:
        """A session whose every save was refused: it exists only in the spool."""
        spool = self._spool
        if spool is None:
            return None
        payload = spool.get(tenant_id, session_id)
        return self._session_from_payload(payload) if payload else None

    def _add_spooled_only(self, dest: dict[str, ChatSession]) -> None:
        spool = self._spool
        if spool is None:
            return
        for tenant_id, session_id in spool.keys():
            key = f"{tenant_id}:{session_id}"
            if key not in dest:
                # Through the merging load: the session may have a primary
                # row that fell outside this load's LIMIT. Read as its own
                # space's (S4-01): the list's is another's, or nothing's.
                try:
                    with statements_of(tenant_id):
                        loaded = self._load_one_from_db(tenant_id, session_id)
                except Exception as exc:
                    if not is_space_refusal(exc):
                        raise
                    # Refused: without its stored row the spool's copy may be
                    # an older chat. Left out of this load, never the rest.
                    logger.warning("[SessionManager] spooled session %s:%s could not be read (%s)",
                                   tenant_id, session_id, type(exc).__name__)
                    continue
                if loaded is not None:
                    dest[key] = loaded

    def _spool_discard(self, tenant_id: str, session_id: str) -> None:
        if self._spool is not None:
            try:
                self._spool.discard(tenant_id, session_id)
            except sqlite3.Error:
                logger.warning(
                    "[SessionManager] spool discard failed for %s:%s",
                    tenant_id,
                    session_id,
                    exc_info=True,
                )

    def _write_durably(self, session: ChatSession) -> None:
        """Write the primary store; if it refuses, the spool keeps the session.

        Raises only when BOTH refuse -- and :class:`ChatDeleted` for a chat
        deleted in this process, which is never written again. The primary
        write stays the one path (``_upsert_db``); nothing else may call it,
        which ``test_session_saves_go_through_the_spool`` enforces.
        """
        tenant_id = session.tenant_id or OWNER_SPACE_ID
        if self._is_deleted(tenant_id, session.session_id, session.thread_id):
            raise ChatDeleted(session.session_id)
        try:
            self._upsert_db(session)
        except Exception as exc:
            if not self._spool_session(session, exc):
                raise
            return
        # The session just written carried any spooled rows (every load
        # overlays the spool), so the entry is now redundant.
        spool = self._spool
        if spool is not None and spool.has(tenant_id, session.session_id):
            self._spool_discard(tenant_id, session.session_id)
            logger.info(
                "[SessionManager] spooled session %s written to the primary store",
                session.session_id,
            )

    def _spool_session(self, session: ChatSession, exc: BaseException) -> bool:
        spool = self._spool
        if spool is None:
            return False
        tenant_id = session.tenant_id or OWNER_SPACE_ID
        try:
            from kazma_core.safety.card_notes import cards_for_storage

            spool.save(
                tenant_id,
                session.session_id,
                cards_for_storage(dataclasses.asdict(session)),
                error=f"{type(exc).__name__}: {exc}",
            )
        except (sqlite3.Error, OSError, ValueError):
            logger.exception(
                "[SessionManager] spool ALSO refused session=%s; the save is lost "
                "if this process stops before a retry succeeds",
                session.session_id,
            )
            return False
        logger.error(
            "[SessionManager] primary store refused session=%s (%s: %s); kept in "
            "the local spool %s",
            session.session_id,
            type(exc).__name__,
            exc,
            spool.path,
        )
        # ops_alerts.alert never raises (AGENTS.md §33).
        from kazma_core.observability.ops_alerts import alert

        alert(
            "session.persist_spooled",
            "The database refused a chat save; it is kept in the local spool.",
            f"session={session.session_id[:12]} error={type(exc).__name__}. "
            "Nothing is lost: the chat shows it on reload and it is written "
            "to the database once the database accepts it.",
            severity="warning",
        )
        return True

    def _drain_spool(self) -> None:
        """Retry every spooled session against the primary store (boot)."""
        spool = self._spool
        if spool is None:
            return
        for tenant_id, session_id in sorted(spool.keys()):
            try:
                with statements_of(tenant_id):
                    session = self._load_one_from_db(tenant_id, session_id)
                    if session is None:
                        continue
                    self._upsert_db(session)
            except Exception as exc:
                logger.warning(
                    "[SessionManager] spooled session %s:%s still refused (%s: %s); "
                    "it stays in the spool and is served from there",
                    tenant_id,
                    session_id,
                    type(exc).__name__,
                    exc,
                )
                continue
            self._spool_discard(tenant_id, session_id)
            key = f"{tenant_id}:{session_id}"
            self._sessions[key] = session
            logger.info(
                "[SessionManager] spooled session %s:%s written to the primary store",
                tenant_id,
                session_id,
            )

    def _load_all_from_db(
        self, limit: int | None = None, target: dict[str, ChatSession] | None = None
    ) -> None:
        """Load sessions into *target* (default: the live cache).

        ``target`` exists so ``_merge_missing_from_db`` can read into a scratch
        dict WITHOUT swapping ``self._sessions``. It used to swap the shared
        attribute out and back around this call, which is a data race on a
        process-wide singleton: any other thread calling ``put()`` during the
        window got the plain scratch ``dict`` and died on ``move_to_end``,
        which only exists on ``OrderedDict``.

        That is not hypothetical — it lost a Telegram reply on 2026-09-21:
        the Web UI polled ``list_all`` (which calls the merge OUTSIDE the lock)
        while a gateway turn was persisting its answer, and the operator got
        "A reply was produced but NOT saved to the transcript."
        """
        dest = self._sessions if target is None else target
        try:
            self._load_all_from_primary(limit=limit, dest=dest)
        finally:
            # A session whose every save was refused has no primary row at all.
            self._add_spooled_only(dest)

    @install_statements("every space's chats, read whole into the one cache this process keeps, keyed by "
                        "space (design section 5)")
    def _load_all_from_primary(
        self, *, limit: int | None, dest: dict[str, ChatSession]
    ) -> None:
        if self._pg:
            from kazma_core.db.pg_helpers import get_pool

            sql = (
                "SELECT tenant_id, session_id, messages, created_at, total_cost, "
                "total_tokens, thread_id, updated_at, title, archived, pinned "
                "FROM kazma_chat_sessions "
                "ORDER BY COALESCE(NULLIF(updated_at,''), created_at) DESC"
            )
            params: tuple = ()
            if limit is not None and limit > 0:
                sql += " LIMIT %s"
                params = (int(limit),)
            rows = get_pool().execute(sql, params if params else None)
            for row in rows:
                session = self._session_from_row(
                    row["tenant_id"], row["session_id"], row["messages"],
                    row["created_at"], row["total_cost"], row["total_tokens"],
                    row["thread_id"], row["updated_at"], row["title"], row["archived"],
                    row["pinned"] if "pinned" in row else None,
                )
                dest[f"{session.tenant_id}:{session.session_id}"] = session
            return

        assert self._conn is not None
        sql = (
            "SELECT tenant_id, session_id, messages, created_at, total_cost, "
            "total_tokens, thread_id, updated_at, title, archived, pinned FROM sessions "
            "ORDER BY COALESCE(NULLIF(updated_at,''), created_at) DESC"
        )
        if limit is not None and limit > 0:
            sql += f" LIMIT {int(limit)}"
        cursor = self._conn.execute(sql)
        rows = cursor.fetchall()
        for row in rows:
            (tenant_id, session_id, messages_str, created_at, total_cost,
             total_tokens, thread_id, updated_at, title, archived, pinned) = row
            session = self._session_from_row(
                tenant_id, session_id, messages_str, created_at, total_cost,
                total_tokens, thread_id, updated_at, title, archived, pinned,
            )
            dest[f"{session.tenant_id}:{session_id}"] = session

    def _merge_missing_from_db(self, limit: int | None = None) -> None:
        """Pull newest DB rows that are not already in the process cache.

        Must not clobber dirty in-memory sessions (a WS path may append
        messages before ``put()``).
        """
        with self._lock:
            before = set(self._sessions.keys())
        scratch: dict[str, ChatSession] = {}
        # Read into `scratch` directly. This used to assign `self._sessions =
        # scratch` and restore it in a `finally`, which races every other
        # thread: SessionManager is a process-wide singleton, `put()` takes
        # `self._lock` but this function did NOT, and a `put()` landing inside
        # the swap window saw a plain `dict` and raised
        # `AttributeError: 'dict' object has no attribute 'move_to_end'`.
        # The reply was then not persisted. The DB read stays OUTSIDE the lock
        # so a slow query cannot stall writers.
        self._load_all_from_db(limit=limit, target=scratch)
        with self._lock:
            for key, sess in scratch.items():
                if key in before or key in self._sessions or self._of_before(sess):
                    continue
                self._sessions[key] = sess

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """The store's lock, for a method that may evict: the chats evicted
        under it are ended once it is released (:meth:`_end_evicted`), never
        under it."""
        try:
            with self._lock:
                yield
        finally:
            self._end_evicted()

    def _end_evicted(self) -> None:
        """End what the chats evicted under the store's lock had running or
        waiting (``chat_runs_end``), now that it is released; a caller still
        holding it (a nested call) leaves them to the outermost one."""
        if self._lock._is_owned():  # type: ignore[attr-defined]  # RLock: held by this thread
            return
        with self._lock:
            evicted, self._evicted = self._evicted, []
        for held, session_id in evicted:
            self._chat_went_away(held, session_id, "chat_store_full")

    def _evict_if_needed(self, tenant_id: str) -> None:
        """Evict the oldest session for this tenant if we exceed max_sessions.
        What an evicted chat had running or waiting ends with it
        (``chat_runs_end``), unless another chat is on its thread -- once the
        store's lock is released (:meth:`_locked`). Under ``_lock``."""
        tenant_keys = [key for key in self._sessions.keys() if key.startswith(f"{tenant_id}:")]
        while len(tenant_keys) > self._max_sessions:
            oldest_key = tenant_keys.pop(0)
            evicted = self._sessions.pop(oldest_key, None)
            _, session_id = oldest_key.split(":", 1)
            self._evicted.append((evicted, session_id))
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                get_pool().execute(
                    "DELETE FROM kazma_chat_sessions WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
            else:
                assert self._conn is not None
                with self._conn:
                    self._conn.execute(
                        "DELETE FROM sessions WHERE tenant_id = ? AND session_id = ?",
                        (tenant_id, session_id),
                    )
            self._spool_discard(tenant_id, session_id)

    # ── DB helpers ──────────────────────────────────────────────────

    def _upsert_db(self, session: ChatSession) -> None:
        """Insert or update a session row (SQLite or Postgres). An approval
        card's notes are written as references (``card_notes
        .cards_for_storage``): a forget's forms and a repository's settings
        stay in the gate registry alone (section 15 I; the recheck of
        6431a0629). Every writer of a chat comes here."""
        from kazma_core.safety.card_notes import cards_for_storage

        messages = cards_for_storage(session.messages)
        try:
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool, json_dumps

                get_pool().execute(
                    """
                    INSERT INTO kazma_chat_sessions (
                        tenant_id, session_id, messages, created_at,
                        total_cost, total_tokens, thread_id, updated_at,
                        title, archived, pinned
                    ) VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, session_id) DO UPDATE SET
                        messages = EXCLUDED.messages,
                        created_at = EXCLUDED.created_at,
                        total_cost = EXCLUDED.total_cost,
                        total_tokens = EXCLUDED.total_tokens,
                        thread_id = EXCLUDED.thread_id,
                        updated_at = EXCLUDED.updated_at,
                        title = EXCLUDED.title,
                        archived = EXCLUDED.archived,
                        pinned = EXCLUDED.pinned
                    """,
                    (
                        session.tenant_id,
                        session.session_id,
                        json_dumps(messages),
                        session.created_at,
                        session.total_cost,
                        session.total_tokens,
                        session.thread_id,
                        session.updated_at,
                        session.title,
                        bool(session.archived),
                        bool(session.pinned),
                    ),
                )
                return

            from kazma_core.db.pg_helpers import json_dumps

            assert self._conn is not None
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO sessions (tenant_id, session_id, messages, created_at,
                                          total_cost, total_tokens, thread_id, updated_at,
                                          title, archived, pinned)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tenant_id, session_id) DO UPDATE SET
                        messages=excluded.messages,
                        created_at=excluded.created_at,
                        total_cost=excluded.total_cost,
                        total_tokens=excluded.total_tokens,
                        thread_id=excluded.thread_id,
                        updated_at=excluded.updated_at,
                        title=excluded.title,
                        archived=excluded.archived,
                        pinned=excluded.pinned
                    """,
                    (
                        session.tenant_id,
                        session.session_id,
                        # Same encoder as Postgres: NUL-free on both backends.
                        json_dumps(messages),
                        session.created_at,
                        session.total_cost,
                        session.total_tokens,
                        session.thread_id,
                        session.updated_at,
                        session.title,
                        int(session.archived),
                        int(session.pinned),
                    ),
                )
            try:
                self._conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except sqlite3.Error:
                logger.debug("[SessionManager] passive checkpoint skipped", exc_info=True)
        except Exception:
            logger.exception(
                "[SessionManager] upsert failed session=%s path=%s",
                session.session_id,
                self.db_path,
            )
            raise

    # ── core CRUD ──────────────────────────────────────────────────

    def _load_one_from_db(self, tenant_id: str, session_id: str) -> ChatSession | None:
        """Load a single session (cache miss path): primary row, else the spool."""
        loaded = self._load_one_from_primary(tenant_id, session_id)
        if loaded is not None:
            return loaded
        return self._spooled_only(tenant_id, session_id)

    def _load_one_from_primary(self, tenant_id: str, session_id: str, *,
                               strict: bool = False) -> ChatSession | None:
        """Load a single primary-store row (overlaid by ``_session_from_row``).
        *strict*: a store that cannot be read raises; else it reads as none --
        but never a refusal (S4-01, H2): the chat is there, and read as none
        it was made anew, empty."""
        try:
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                row = get_pool().execute_one(
                    "SELECT tenant_id, session_id, messages, created_at, total_cost, "
                    "total_tokens, thread_id, updated_at, title, archived, pinned "
                    "FROM kazma_chat_sessions WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
                if not row:
                    return None
                return self._session_from_row(
                    row["tenant_id"], row["session_id"], row["messages"],
                    row["created_at"], row["total_cost"], row["total_tokens"],
                    row["thread_id"], row["updated_at"], row["title"], row["archived"],
                    row["pinned"] if "pinned" in row else None,
                )

            assert self._conn is not None
            cursor = self._conn.execute(
                "SELECT tenant_id, session_id, messages, created_at, total_cost, "
                "total_tokens, thread_id, updated_at, title, archived, pinned "
                "FROM sessions WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            )
            row = cursor.fetchone()
        except Exception as exc:
            if strict or is_space_refusal(exc):
                raise
            logger.debug("[SessionManager] DB load failed for %s", session_id, exc_info=True)
            return None
        if not row:
            return None
        (
            tenant_id, session_id, messages_str, created_at, total_cost,
            total_tokens, thread_id, updated_at, title, archived, pinned,
        ) = row
        return self._session_from_row(
            tenant_id, session_id, messages_str, created_at, total_cost,
            total_tokens, thread_id, updated_at, title, archived, pinned,
        )

    def get(self, session_id: str) -> ChatSession | None:
        """Return the current tenant's session for ``session_id`` or ``None``."""
        with self._lock:
            tenant_id = _space()
            key = f"{tenant_id}:{session_id}"
            if (tenant_id, session_id) in self._deleted:
                return None  # its row's removal may still be tried again
            session = self._sessions.get(key)
            if session is not None:
                self._sessions.move_to_end(key)
                return session

            loaded = self._load_one_from_db(tenant_id, session_id)
            if loaded is not None:
                self._sessions[f"{loaded.tenant_id}:{loaded.session_id}"] = loaded
                return loaded
            return None

    def get_or_create(
        self,
        session_id: str | None = None,
        *,
        durable: bool = True,
        thread_id: str = "",
    ) -> ChatSession:
        """Get an existing session or create a new one.

        If ``session_id`` is ``None`` a fresh UUID is generated.  If a
        session with the given ID already exists (memory **or DB**) it is
        returned — never invent an empty row over existing history. A supplied
        *thread_id* fills an unset binding under the same lock; an existing
        binding is never replaced.

        *durable* (default True): write the new empty shell to the DB.
        Pass ``durable=False`` for HTTP UI bind so we do not pollute
        the sidebar with "Web Session · 0 msgs" until the first real message
        (which calls :meth:`put` and persists).

        Raises :class:`ChatDeleted` for a chat deleted in this process.
        """
        with self._locked():
            tenant_id = _space()
            if session_id:
                if self._is_deleted(tenant_id, session_id, thread_id):
                    raise ChatDeleted(session_id)
                existing = self.get(session_id)
                if existing is not None:
                    if thread_id and not existing.thread_id:
                        existing.thread_id = thread_id
                        if durable or existing.messages:
                            self._write_durably(existing)
                    return existing

            sid = session_id or str(uuid.uuid4())
            key = f"{tenant_id}:{sid}"
            session = ChatSession(session_id=sid, tenant_id=tenant_id, thread_id=thread_id)
            self._sessions[key] = session
            if durable:
                self._write_durably(session)
            self._evict_if_needed(tenant_id)
            return session

    def _spooled_by_thread(self, tenant_id: str, thread_id: str) -> ChatSession | None:
        """A spool-only session found by its thread (every save was refused)."""
        spool = self._spool
        if spool is None:
            return None
        for t, sid in spool.keys():
            if t != tenant_id:
                continue
            loaded = self._spooled_only(t, sid)
            if loaded is not None and loaded.thread_id == thread_id:
                self._sessions[f"{t}:{sid}"] = loaded
                return loaded
        return None

    def thread_is_exclusive(self, thread_id: str) -> bool:
        """Refuse legacy global graph bindings shared with another tenant.

        Check memory, durable rows and the spool. Store errors raise so the
        ownership boundary fails closed even when a session is cached.
        """
        tenant_id = _space()
        with self._lock:
            if any(s.thread_id == thread_id and s.tenant_id != tenant_id
                   for s in self._sessions.values()):
                return False
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                row = get_pool().execute_one(
                    "SELECT 1 FROM kazma_chat_sessions WHERE thread_id=%s AND tenant_id<>%s LIMIT 1",
                    (thread_id, tenant_id),
                )
            else:
                assert self._conn is not None
                row = self._conn.execute(
                    "SELECT 1 FROM sessions WHERE thread_id=? AND tenant_id<>? LIMIT 1",
                    (thread_id, tenant_id),
                ).fetchone()
            if row:
                return False
            if self._spool is not None:
                for owner, sid in self._spool.keys():
                    if owner != tenant_id:
                        payload = self._spool.get(owner, sid)
                        if payload and payload.get("thread_id") == thread_id:
                            return False
            return True

    def get_by_thread_id(self, thread_id: str) -> ChatSession | None:
        """Return the current tenant's session associated with ``thread_id``."""
        if not thread_id:
            return None
        with self._lock:
            tenant_id = _space()
            for key, session in self._sessions.items():
                if key.startswith(f"{tenant_id}:") and session.thread_id == thread_id:
                    if (tenant_id, session.session_id) in self._deleted:
                        continue  # another chat may be on the thread
                    self._sessions.move_to_end(key)
                    return session

            try:
                if self._pg:
                    from kazma_core.db.pg_helpers import get_pool

                    row = get_pool().execute_one(
                        "SELECT tenant_id, session_id, messages, created_at, total_cost, "
                        "total_tokens, thread_id, updated_at, title, archived, pinned "
                        "FROM kazma_chat_sessions WHERE tenant_id = %s AND thread_id = %s",
                        (tenant_id, thread_id),
                    )
                    if not row:
                        return self._spooled_by_thread(tenant_id, thread_id)
                    loaded = self._session_from_row(
                        row["tenant_id"], row["session_id"], row["messages"],
                        row["created_at"], row["total_cost"], row["total_tokens"],
                        row["thread_id"], row["updated_at"], row["title"], row["archived"],
                        row["pinned"] if "pinned" in row else None,
                    )
                else:
                    assert self._conn is not None
                    row = self._conn.execute(
                        "SELECT tenant_id, session_id, messages, created_at, total_cost, "
                        "total_tokens, thread_id, updated_at, title, archived, pinned "
                        "FROM sessions WHERE tenant_id = ? AND thread_id = ?",
                        (tenant_id, thread_id),
                    ).fetchone()
                    if not row:
                        return self._spooled_by_thread(tenant_id, thread_id)
                    loaded = self._session_from_row(*row)
            except Exception as exc:
                if is_space_refusal(exc):
                    raise  # the chat is there, and refused: never "no such chat" (S4-01, H2)
                logger.debug(
                    "[SessionManager] thread lookup failed for %s",
                    thread_id,
                    exc_info=True,
                )
                return None

            if (tenant_id, loaded.session_id) in self._deleted:
                return None
            self._sessions[f"{loaded.tenant_id}:{loaded.session_id}"] = loaded
            return loaded

    # ── Deleted stays deleted ─────────────────────────────────────────

    def _is_deleted(self, tenant_id: str, session_id: str, thread_id: str = "") -> bool:
        """Whether the chat was deleted in this process: under its session id
        in its space, under a thread of that space (a row minted from the
        thread alone is the same chat), with its whole space, or its thread
        ended."""
        return (
            (tenant_id, session_id) in self._deleted
            or tenant_id in self._erased
            or threads.thread_ended(session_id, tenant_id)
            or bool(thread_id and threads.thread_ended(thread_id))
        )

    def mark_deleted(self, session_id: str, thread_id: str) -> None:
        """From here on nothing writes the bound space's chat *session_id*,
        nothing lists it, and its thread *thread_id* runs no turn: it was
        deleted, or it is leaving for another space (a move's handover, or
        one settled after a restart). Its row may still be there."""
        tenant_id = _space()
        with self._deleted_lock:
            self._deleted[(tenant_id, session_id)] = None
            self._deleted.move_to_end((tenant_id, session_id))
            while len(self._deleted) > DELETED_CHATS_KEPT:
                self._deleted.popitem(last=False)
        threads.end_thread(thread_id, tenant_id)

    def unmark_deleted(self, session_id: str, thread_id: str) -> None:
        """Take the mark away: the chat stays (a move that was put back)."""
        with self._deleted_lock:
            self._deleted.pop((_space(), session_id), None)
        threads.begin_again(thread_id)

    def unmark_if_held(self, session_id: str, thread_id: str) -> None:
        """As :meth:`unmark_deleted`, while the row is still there: a chat its
        person deleted stays deleted. One step under the store's lock, as a
        delete is, so none comes between. Raises when the store cannot say."""
        with self._lock:
            if self.held(session_id) is not None:
                self.unmark_deleted(session_id, thread_id)

    def chat_deleted(self, session_id: str = "", thread_id: str = "") -> bool:
        """Whether a chat was deleted in this process: *session_id* in the
        bound space, or *thread_id* in any (a thread is one chat's). Memory
        only: no store is read, and no save is waited for."""
        if thread_id and threads.thread_ended(thread_id):
            return True
        return bool(session_id) and self._is_deleted(_space(), session_id, thread_id)

    def begin_again(self, thread_id: str) -> None:
        """A chat app's chat is named by its sender (``gw-<platform>-...``):
        the next message starts it again after it was deleted. Only the
        gateway calls this, for a message that just came in. Memory only, as
        :meth:`chat_deleted`."""
        with self._deleted_lock:
            for key in [k for k in self._deleted if k[1] == thread_id]:
                del self._deleted[key]
        threads.begin_again(thread_id)

    def space_erased(self, space: str) -> None:
        """*space* was erased (``spaces_api``): from here on nothing writes a
        chat of it, and what was written while it was erased goes -- a copy
        held since before brought an erased chat back. What its chats ran or
        waited for ended before any of its rows went (``erase_space`` ->
        ``chat_runs_end.end_space_runs``). Raises when the store cannot
        remove it."""
        with self._lock:
            with self._deleted_lock:
                self._erased.add(space)
            threads.end_space(space)
            self._let_go(space)
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                get_pool().execute("DELETE FROM kazma_chat_sessions WHERE tenant_id = %s", (space,))
            else:
                assert self._conn is not None
                with self._conn:
                    self._conn.execute("DELETE FROM sessions WHERE tenant_id = ?", (space,))
            # Not ``_spool_discard``, which only says it: a copy left there
            # would be written to the store at the next start.
            for owner, session_id in self._spool.keys() if self._spool is not None else ():
                if owner == space:
                    self._spool.discard(owner, session_id)

    def _chat_went_away(self, held: ChatSession | None, session_id: str, reason: str) -> None:
        """What the chat *session_id* (row *held*) had running or waiting
        ends (``chat_runs_end``): its thread's turn, unless another chat of
        the bound space is on the thread. Blocking; never raises."""
        from kazma_core.db.pg_helpers import store_errors

        thread_id = str(getattr(held, "thread_id", "") or session_id)
        try:
            if self.another_chat_on(thread_id, session_id):
                return
        except (*store_errors(), LookupError):  # the store's own removal stands; what still runs is said
            logger.warning("[SessionManager] chat %s left the store (%s), but what it ran was not ended",
                           session_id, reason, exc_info=True)
            return
        from kazma_ui.chat_runs_end import chat_went_away

        chat_went_away(thread_id, reason=reason, title=str(getattr(held, "title", "") or ""))

    def space_arrived(self, space: str) -> None:
        """*space* was brought in from its bundle (``spaces_api``): what this
        process remembers of it is of before -- chats deleted there, and
        copies that hold what was said after the bundle was made, which are
        not written any more. The store's rows are the space. Its chats are
        written from the first step here: the bundle is in already, and the
        rest (its threads run) reads a store that may be busy."""
        with self._lock:
            with self._deleted_lock:
                self._erased.discard(space)
                for key in [k for k in self._deleted if k[0] == space]:
                    del self._deleted[key]
            self._arrived[space] = next(_order)
            self._let_go(space)
        threads.space_begins_again(space)

    def _of_before(self, session: ChatSession) -> bool:
        """Whether this copy was read before its space was brought back."""
        return self._arrived.get(session.tenant_id or OWNER_SPACE_ID, 0) > session._made

    def _let_go(self, space: str) -> None:
        """Drop the space's cached chats. The caller holds the lock."""
        for key in [k for k in self._sessions if k.startswith(f"{space}:")]:
            del self._sessions[key]
        self._list_refreshed_at.pop(space, None)

    def store_card_notes_as_references(self) -> tuple[str, dict[str, int]]:
        """Store every stored chat's approval cards' notes as references,
        once (section 15 I): :func:`_rewrite_card_notes` over this store --
        its Postgres table, or its SQLite file through its own connection
        under its lock.

        The chats in hand are left as they are: they are the live chats, and
        the next save of each stores references (``_upsert_db``). Replacing
        their messages here, under the store's lock but not the chat's,
        dropped a reply written meanwhile (the recheck of 2081c77fa)."""
        if self._pg:
            return _rewrite_card_notes(_PgChats())
        return _rewrite_card_notes(_SqliteChats(lambda: self._conn, self._lock))

    def put(self, session: ChatSession) -> None:
        """Insert or replace a session in the store. A chat deleted in this
        process is not written again (:class:`ChatDeleted`'s rule), nor a copy
        of one of before its space was erased and brought back."""
        try:
            self._put(session)
        except ChatDeleted:
            logger.info("[SessionManager] not saved: chat %s was deleted", session.session_id[:12])

    def _put(self, session: ChatSession) -> None:
        """:meth:`put`, for a caller that says whether it was saved: raises
        :class:`ChatDeleted` when it is not written."""
        with self._locked():
            tenant_id = session.tenant_id or _space()
            session.tenant_id = tenant_id
            if self._is_deleted(tenant_id, session.session_id, session.thread_id) or self._of_before(session):
                raise ChatDeleted(session.session_id)
            session.updated_at = datetime.now(UTC).isoformat()

            # Auto-generate a title from the first user message if none set.
            if not session.title:
                session.title = session.auto_title()

            key = f"{tenant_id}:{session.session_id}"
            self._sessions[key] = session
            # LRU: mark as most-recently-used.
            self._sessions.move_to_end(key)
            self._write_durably(session)
            self._evict_if_needed(tenant_id)

    def _refresh_from_db(self, session_id: str) -> None:
        """Force-reload a session from the database, bypassing the in-memory cache.

        For gw-* platform sessions (Telegram/Discord/Slack), the gateway
        writes directly to Postgres (bypassing this process's in-memory
        cache). The cache can be stale — missing the latest assistant
        response. This method reloads from DB and replaces the cached entry
        so the Web UI always shows current data.

        Safe to call even if the session doesn't exist in the DB yet.
        """
        with self._lock:
            tenant_id = _space()
            loaded = self._load_one_from_db(tenant_id, session_id)
            if loaded is not None:
                key = f"{loaded.tenant_id}:{loaded.session_id}"
                self._sessions[key] = loaded
                self._sessions.move_to_end(key)

    @contextlib.contextmanager
    def transact(self, session_id: str) -> Iterator[ChatSession]:
        """Serialize read-modify-write on *session_id* (T4).

        Per-session lock held while the caller mutates the ChatSession,
        then the transaction calls :meth:`put` before releasing. Without
        this, the live incremental persist, the detached done_callback
        persist, and /reset could interleave on the same message list and
        last-write-wins could drop a concurrent update.

        Raises :class:`ChatDeleted` when the chat was deleted, before or while
        it was changed: what was not written is never called saved.

        Usage::

            with store.transact(session_id) as sess:
                sess.messages.append(...)
        """
        with self._mutation(session_id):
            session = self.get(session_id)
            if session is None:
                if self.chat_deleted(session_id):
                    raise ChatDeleted(session_id)
                raise KeyError(f"session not found: {session_id}")
            yield session
            self._put(session)

    def _mutation(self, session_id: str) -> threading.Lock:
        """The per-session mutation lock (T4)."""
        with self._lock:
            lock = self._mutation_locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._mutation_locks[session_id] = lock
            return lock

    def snapshot(self, session_id: str) -> ChatSession | None:
        """A copy of the chat as it is now, taken under its mutation lock."""
        with self._mutation(session_id):
            session = self.get(session_id)
            return copy.deepcopy(session) if session is not None else None

    def held(self, session_id: str) -> ChatSession | None:
        """The bound space's row of *session_id* as the store holds it now --
        never the cache, and whether or not the chat is marked deleted.
        Raises when the store cannot be read: "no row" is an answer a move
        acts on. Under the store's lock, as every read of its one SQLite
        connection: read beside another chat's read it answered "no row" for
        one that is there, and so did theirs."""
        tenant_id = _space()
        with self._lock:
            loaded = self._load_one_from_primary(tenant_id, session_id, strict=True)
            return loaded if loaded is not None else self._spooled_only(tenant_id, session_id)

    def hand_over(self, session_id: str, *, messages: list[dict[str, Any]], to: ChatSession,
                  commit: Callable[[], bool]) -> bool:
        """The bound space's chat *session_id* goes on as its copy *to* (in
        ``to.tenant_id``, under its own new ids), in one step: Spaces S2-12's
        move. Only while the chat still holds exactly *messages* -- what was
        copied -- and *commit* (called at once when the copy's row is stored,
        the last thing written of it) says the move stands; else nothing
        changes, the copy's row is gone, and False.

        Once it stands the chat is marked deleted (:meth:`mark_deleted`); its
        row is deleted by the move's own delete. Every writer of either chat
        waits for its locks meanwhile, so a message sent during the move is in
        the chat before (and the move does not happen) or is refused (the
        chat is deleted): never lost, never in both. The title, pin and
        archive are the chat's own at this moment."""
        with self._mutation(session_id), self._mutation(to.session_id), self._locked():
            current = self.get(session_id)
            if current is None or current.messages != messages:
                return False
            # The copy's row is the space's it goes to (S4-01): the move is
            # bound to the one it leaves. A row refused there was spooled, and
            # the move went on with its only copy in the spool.
            try:
                with statements_of(to.tenant_id):
                    self._put(dataclasses.replace(to, title=current.title, archived=current.archived,
                                                  pinned=current.pinned, created_at=current.created_at))
            except ChatDeleted:  # its new space was erased
                return False
            committed = False
            try:
                committed = commit()
            finally:
                if not committed:  # nobody has seen it
                    with statements_of(to.tenant_id):
                        self._delete_row(str(to.tenant_id), to.session_id)
            if committed:
                self.mark_deleted(session_id, current.thread_id or session_id)
            return committed

    def add_usage(self, session_id: str, tokens: int, cost: float) -> tuple[int, float]:
        """Increment cumulative session usage totals (T4-serialized).

        Called by both transports at end-of-turn so the header cost/token
        badges survive page refreshes: ``ChatSession.total_tokens`` /
        ``total_cost`` are the cumulative source of truth (per-turn usage
        lives on the assistant message dict). Returns the new
        ``(total_tokens, total_cost)``; falls back to the increment values
        when the session is missing or the write fails so callers can still
        emit sane payloads.
        """
        tokens = int(tokens or 0)
        cost = float(cost or 0.0)
        totals: tuple[int, float] = (tokens, cost)
        try:
            with self.transact(session_id) as sess:
                sess.total_tokens += tokens
                sess.total_cost = round(sess.total_cost + cost, 6)
                totals = (sess.total_tokens, sess.total_cost)
        except Exception as exc:
            logger.debug(
                "[SessionManager] add_usage skipped for %s: %s", session_id, exc
            )
        return totals

    def delete(self, session_id: str) -> None:
        """Remove a session: the person's delete. No-op if not found. Nothing
        written late brings it back (:meth:`chat_deleted`). Raises when the
        store cannot say whether it is there."""
        with self._lock:
            held = self.get(session_id) or self.held(session_id)
            self._delete_row(_space(), session_id)
            if held is not None:
                thread_id = held.thread_id or session_id
                # A thread another chat of the space is on runs on.
                self.mark_deleted(session_id, "" if self.another_chat_on(thread_id, session_id) else thread_id)

    def another_chat_on(self, thread_id: str, session_id: str, *, showing: bool = False) -> bool:
        """Whether a chat of the bound space other than *session_id* is on the
        thread: a chat app's auto-titled twin and the named chat it was kept
        for (``sessions.directory.prune_twin_sessions`` archives the twin).
        Deleting one leaves the other, and its thread, as they are. With
        *showing*, one that is not archived. Raises when the store cannot be
        read."""
        tenant_id = _space()
        if not thread_id:
            return False

        def another(sid: str, tid: str, archived: Any) -> bool:
            return (sid != session_id and (tid or sid) == thread_id and not (showing and archived)
                    and (tenant_id, sid) not in self._deleted)

        with self._lock:
            if any(another(s.session_id, s.thread_id, s.archived) for s in self._sessions.values()
                   if (s.tenant_id or OWNER_SPACE_ID) == tenant_id):
                return True
            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                rows = [(r["session_id"], r["thread_id"], r["archived"]) for r in get_pool().execute(
                    "SELECT session_id, thread_id, archived FROM kazma_chat_sessions "
                    "WHERE tenant_id = %s AND (thread_id = %s OR session_id = %s)",
                    (tenant_id, thread_id, thread_id))]
            else:
                assert self._conn is not None
                rows = self._conn.execute(
                    "SELECT session_id, thread_id, archived FROM sessions "
                    "WHERE tenant_id = ? AND (thread_id = ? OR session_id = ?)",
                    (tenant_id, thread_id, thread_id)).fetchall()
            return any(another(str(sid), str(tid or ""), archived) for sid, tid, archived in rows)

    def delete_if(self, session_id: str, unchanged: Callable[[ChatSession], bool]) -> bool:
        """Remove the bound space's *session_id* -- marked deleted already, so
        nothing writes it -- only while *unchanged* says its row is still what
        a move copied. Compared and removed under its mutation lock. True: it
        is gone (or was); False: it changed, and nothing was removed. Raises
        when the store cannot be read."""
        with self._mutation(session_id), self._lock:
            row = self.held(session_id)
            if row is not None and not unchanged(row):
                return False
            self._delete_row(_space(), session_id)
            return True

    def _delete_row(self, tenant_id: str, session_id: str) -> None:
        """Take a session's row out of the cache, the store and the spool."""
        with self._lock:
            self._sessions.pop(f"{tenant_id}:{session_id}", None)

            if self._pg:
                from kazma_core.db.pg_helpers import get_pool

                get_pool().execute(
                    "DELETE FROM kazma_chat_sessions WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
            else:
                assert self._conn is not None
                with self._conn:
                    self._conn.execute(
                        "DELETE FROM sessions WHERE tenant_id = ? AND session_id = ?",
                        (tenant_id, session_id),
                    )
            # Otherwise the next load would bring the deleted chat back.
            self._spool_discard(tenant_id, session_id)

    def prune_empty_web_sessions(
        self,
        *,
        max_age_seconds: float = EMPTY_WEB_SESSION_GC_SECONDS,
    ) -> int:
        """Delete empty non-gateway web shells older than *max_age_seconds*.

        Returns the number of sessions removed. Safe to call from the list
        endpoint — never touches gateway (``gw-*``) sessions or any session
        that has messages / a custom title / pin.
        """
        now = datetime.now(UTC)
        removed = 0
        # Snapshot ids under lock, delete outside the iteration to reuse delete().
        to_delete: list[str] = []
        with self._lock:
            tenant_id = _space()
            for key, sess in list(self._sessions.items()):
                if not key.startswith(f"{tenant_id}:"):
                    continue
                if not self._is_empty_web_shell(sess):
                    continue
                age = self._session_age_seconds(sess, now=now)
                if age is None or age < max_age_seconds:
                    continue
                to_delete.append(sess.session_id)
        for sid in to_delete:
            try:
                # Not remembered as deleted: a tab still open on an empty
                # chat may send its first message yet.
                self._delete_row(tenant_id, sid)
                removed += 1
            except Exception:
                logger.debug(
                    "[SessionManager] prune_empty_web_sessions failed for %s",
                    sid,
                    exc_info=True,
                )
        if removed:
            logger.info(
                "[SessionManager] Pruned %d empty web session shell(s)",
                removed,
            )
        return removed

    @staticmethod
    def _is_empty_web_shell(sess: ChatSession) -> bool:
        """True for unpinned, untitled, message-less non-gateway web rows."""
        sid = sess.session_id or ""
        if sid.startswith("gw-"):
            return False
        if sess.messages:
            return False
        if sess.pinned:
            return False
        # Keep user-renamed shells even if empty.
        title = (sess.title or "").strip()
        if title and title.lower() not in ("web session", "web", "new chat"):
            return False
        return True

    @staticmethod
    def _session_age_seconds(
        sess: ChatSession,
        *,
        now: datetime | None = None,
    ) -> float | None:
        raw = sess.updated_at or sess.created_at or ""
        if not raw:
            return None
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            ref = now or datetime.now(UTC)
            return max(0.0, (ref - ts).total_seconds())
        except Exception:
            return None

    def list_all(
        self,
        include_archived: bool = False,
        *,
        include_empty: bool = False,
        prune_empty: bool = True,
    ) -> list[ChatSession]:
        """Return sessions for the current tenant, newest-first.

        Archived sessions are excluded by default (they clutter the sidebar).
        Pass ``include_archived=True`` to get everything (for the archive view).

        Empty non-gateway web shells are hidden by default (``include_empty``)
        and aged ones are garbage-collected when ``prune_empty`` is True so
        the sidebar does not accumulate "Web Session · 0 msgs" forever.
        """
        tenant_id = _space()
        self._refresh_for_list(tenant_id, prune=prune_empty)

        # The lock only for the copy: filtering and sorting 200 sessions
        # under it made every concurrent list wait for the others (FA-278).
        with self._lock:
            held = list(self._sessions.items())
        with self._deleted_lock:
            deleted = set(self._deleted)
        sessions: list[ChatSession] = []
        seen_sids: set[str] = set()
        for key, sess in held:
            if sess.session_id in seen_sids:
                continue
            if not key.startswith(f"{tenant_id}:") or (tenant_id, sess.session_id) in deleted:
                continue
            if not include_archived and sess.archived:
                continue
            if not include_empty and self._is_empty_web_shell(sess):
                continue
            sessions.append(sess)
            seen_sids.add(sess.session_id)

        # Sort by updated_at descending (newest activity first).
        # Fall back to created_at for old sessions without updated_at.
        sessions.sort(
            key=lambda s: s.updated_at or s.created_at or "",
            reverse=True,
        )
        return sessions

    def _refresh_for_list(self, tenant_id: str, *, prune: bool) -> None:
        """Re-read the database and prune, when this tenant's list is due.

        Due once every :data:`LIST_REFRESH_SECONDS`. The first refresh is
        waited for (a list must hold the database's sessions); after it, one
        caller refreshes and the others list what the cache holds rather
        than queue behind it. A list made inside the refresh (the twin
        prune lists) does not refresh again.
        """
        if getattr(self._list_refreshing, "active", False):
            return
        last = self._list_refreshed_at.get(tenant_id)
        if last is not None and time.monotonic() - last < LIST_REFRESH_SECONDS:
            return
        if not self._list_refresh_lock.acquire(blocking=last is None):
            return
        self._list_refreshing.active = True
        try:
            last = self._list_refreshed_at.get(tenant_id)
            if last is not None and time.monotonic() - last < LIST_REFRESH_SECONDS:
                return
            if prune:
                try:
                    self.prune_empty_web_sessions()
                except Exception:
                    logger.debug("[SessionManager] prune_empty_web_sessions raised", exc_info=True)
                try:
                    from kazma_core.sessions.directory import prune_twin_sessions

                    prune_twin_sessions(apply=True)
                except Exception:
                    logger.debug("[SessionManager] prune_twin_sessions raised", exc_info=True)
            try:
                self._merge_missing_from_db(limit=min(self._max_sessions, 200))
            except Exception:
                logger.debug("[SessionManager] list_all db refresh skipped", exc_info=True)
            self._list_refreshed_at[tenant_id] = time.monotonic()
        finally:
            self._list_refreshing.active = False
            self._list_refresh_lock.release()

    def _live(self, session_id: str) -> ChatSession | None:
        """:meth:`get`, refusing a chat deleted in this process."""
        session = self.get(session_id)
        if session is None and self.chat_deleted(session_id):
            raise ChatDeleted(session_id)
        return session

    def rename(self, session_id: str, title: str) -> ChatSession | None:
        """Set a custom title on a session. Returns the session or None;
        raises :class:`ChatDeleted` for one deleted in this process."""
        with self._lock:
            session = self._live(session_id)
            if session is None:
                return None
            session.title = title.strip()[:120]
            self._write_durably(session)
            return session

    def set_archived(self, session_id: str, archived: bool) -> ChatSession | None:
        """Archive or unarchive a session, as :meth:`rename` answers."""
        with self._lock:
            session = self._live(session_id)
            if session is None:
                return None
            session.archived = archived
            self._write_durably(session)
            return session

    def set_pinned(self, session_id: str, pinned: bool) -> ChatSession | None:
        """Pin or unpin a session (stays at the top of the sidebar), as
        :meth:`rename` answers."""
        with self._lock:
            session = self._live(session_id)
            if session is None:
                return None
            session.pinned = pinned
            self._write_durably(session)
            return session

    # ── convenience helpers used by SSE transport ──────────────────

    def update_from_dict(self, session_id: str, data: dict[str, Any]) -> ChatSession:
        """Mirror a dict-based session (SSE format) into the shared store.

        The SSE transport historically stored sessions as plain dicts
        with keys ``messages``, ``total_cost`` and ``total_tokens``.
        This helper upserts that data into a :class:`ChatSession` so the
        WebSocket session-list / message-history endpoints see it. Raises
        :class:`ChatDeleted` for a chat deleted in this process.
        """
        with self._locked():
            tenant_id = _space()
            key = f"{tenant_id}:{session_id}"
            if self._is_deleted(tenant_id, session_id, str(data.get("thread_id") or "")):
                raise ChatDeleted(session_id)
            session = self._sessions.get(key)
            if session is None:
                session = ChatSession(session_id=session_id, tenant_id=tenant_id)
                self._sessions[key] = session

            session.messages = list(data.get("messages", []))
            session.trim_messages()
            session.total_cost = data.get("total_cost", 0.0)
            session.total_tokens = data.get("total_tokens", 0)
            session.thread_id = data.get("thread_id", session.thread_id)
            session.updated_at = datetime.now(UTC).isoformat()

            # Auto-generate title from first user message if not set.
            if not session.title:
                session.title = session.auto_title()

            # LRU: mark as most-recently-used.
            self._sessions.move_to_end(key)
            self._write_durably(session)
            self._evict_if_needed(tenant_id)
            return session

    def clear(self) -> None:
        """Remove every session (mainly for tests)."""
        tenant_id = _space()
        if self._pg:
            from kazma_core.db.pg_helpers import get_pool

            get_pool().execute(
                "DELETE FROM kazma_chat_sessions WHERE tenant_id = %s",
                (tenant_id,),
            )
        else:
            assert self._conn is not None
            with self._lock, self._conn:
                self._conn.execute(
                    "DELETE FROM sessions WHERE tenant_id = ?",
                    (tenant_id,),
                )

        keys_to_remove = [
            key for key in self._sessions.keys()
            if key.startswith(f"{tenant_id}:")
        ]
        for key in keys_to_remove:
            self._sessions.pop(key, None)
        if self._spool is not None:
            for t, sid in self._spool.keys():
                if t == tenant_id:
                    self._spool_discard(t, sid)

    def close(self) -> None:
        """Explicitly close the database connection and flush WAL checkpoint."""
        with self._lock:
            if self._spool is not None:
                self._spool.close()
                self._spool = None
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(FULL)")
                    self._conn.close()
                except Exception as exc:
                    logger.debug("[SessionManager] error closing db: %s", exc)
                finally:
                    self._conn = None


# ── Chats written before: their cards' notes stored as references ────────

#: The mark that the stored chats keep their approval cards' notes as
#: references (:func:`_rewrite_card_notes`), kept in the chat store itself, so
#: a restored store brings back its own "not yet": a mark in the data dir
#: survived a restored dump or file, and the chats it brought back kept their
#: notes whole for good (the recheck of f14852a7d). A SQLite chat file's
#: ``PRAGMA user_version`` (declared in ``store_registry.STORES``)...
CARD_NOTES_VERSION = CHAT_NOTES_AS_REFERENCES_VERSION
#: ...and on Postgres, a row of the settings in the same database
#: (``kazma_settings``, in every dump with the chats). Named in
#: ``safety.card_notes``, where an importer of chat rows reads them.
CARD_NOTES_KEY = CHAT_NOTES_AS_REFERENCES_KEY
#: Only a chat whose messages say this can hold a card's notes.
_HOLDS_CARD_NOTES = '%"card_notes"%'
#: Chats read a statement, and written a transaction.
_CARD_NOTES_BATCH = 200
#: Tries at a start before an alert says the rewrite keeps failing, and the
#: wait between two.
_CARD_NOTES_TRIES = 3
_CARD_NOTES_RETRY_S = 60.0


class _RewriteStoppedError(Exception):
    """The chat store closed, or the process began to stop, mid-rewrite."""


class _UnreadableChatError(ValueError):
    """A stored chat's messages hold a card's notes and do not decode."""


def _rewritten_messages(messages: Any) -> str | None:
    """*messages* as stored with every card's notes as references, or None
    when nothing in them changes. :class:`_UnreadableChatError` when they do
    not decode: they may keep a card's notes whole, and no write can say
    otherwise (the recheck of 25b85517d: such a row was kept in silence)."""
    from kazma_core.db.pg_helpers import json_dumps
    from kazma_core.safety.card_notes import cards_for_storage

    try:
        held = json.loads(messages) if isinstance(messages, str) else messages
    except (TypeError, ValueError) as exc:
        raise _UnreadableChatError(str(type(exc).__name__)) from exc
    kept = cards_for_storage(held)
    return None if kept == held else json_dumps(kept)


class _PgChats:
    """The Postgres chat table for the rewrite: every space's chats, so its
    statements are the install's own (no request reaches them; without the
    door a checkout raises ``NoSpaceBound`` once the second lock is armed)."""

    @install_statements("every space's stored chats, a batch by key, read to store their approval cards' "
                        "notes as references once")
    def batch(self, after: tuple[str, str] | None) -> list[tuple[tuple[str, str], str]]:
        from kazma_core.db.pg_helpers import get_pool

        tenant_id, session_id = after if after is not None else ("", "")
        rows = get_pool().execute(
            "SELECT tenant_id, session_id, messages::text AS messages FROM kazma_chat_sessions "
            "WHERE messages::text LIKE %s AND (%s OR (tenant_id, session_id) > (%s, %s)) "
            "ORDER BY tenant_id, session_id LIMIT %s",
            (_HOLDS_CARD_NOTES, after is None, tenant_id, session_id, _CARD_NOTES_BATCH)) or []
        return [((row["tenant_id"], row["session_id"]), row["messages"]) for row in rows]

    @install_statements("every space's stored chats whose approval cards' notes are stored as references "
                        "once, each only if it still holds what was read")
    def write(self, changes: list[tuple[tuple[str, str], str, str]]) -> int:
        from kazma_core.db.pg_helpers import get_pool

        pool, done = get_pool(), 0
        for (tenant_id, session_id), old, new in changes:
            done += len(pool.execute(
                "UPDATE kazma_chat_sessions SET messages = %s::jsonb "
                "WHERE tenant_id = %s AND session_id = %s AND messages::text = %s RETURNING 1",
                (new, tenant_id, session_id, old)) or [])
        return done

    def done(self) -> bool:
        """Whether this database's mark (:data:`CARD_NOTES_KEY`) says the rewrite ran."""
        from kazma_core.config_store import get_config_store

        return bool(get_config_store().get(CARD_NOTES_KEY))

    def mark(self, counts: dict[str, int]) -> None:
        from kazma_core.config_store import get_config_store

        get_config_store().set(CARD_NOTES_KEY, dict(counts), category="internal")

    @staticmethod
    def names(keys: list[tuple[str, str]]) -> list[str]:
        """Each chat's "space/chat id"."""
        return [f"{tenant_id}/{session_id}" for tenant_id, session_id in keys]


class _SqliteChats:
    """The SQLite chat file for the rewrite: the chat store's connection
    under its lock (a closed store stops it), or a connection of its own."""

    def __init__(self, conn_of: Callable[[], sqlite3.Connection | None], lock: Any) -> None:
        self._conn_of = conn_of
        self._lock = lock

    def _conn(self) -> sqlite3.Connection:
        conn = self._conn_of()
        if conn is None:
            raise _RewriteStoppedError
        return conn

    def batch(self, after: int | None) -> list[tuple[int, str]]:
        with self._lock:
            rows = self._conn().execute(
                "SELECT rowid, messages FROM sessions WHERE rowid > ? AND messages LIKE ? ORDER BY rowid LIMIT ?",
                (after or 0, _HOLDS_CARD_NOTES, _CARD_NOTES_BATCH)).fetchall()
        return [(int(rowid), messages) for rowid, messages in rows]

    def write(self, changes: list[tuple[int, str, str]]) -> int:
        with self._lock:
            conn = self._conn()
            with conn:
                return sum(conn.execute("UPDATE sessions SET messages = ? WHERE rowid = ? AND messages = ?",
                                        (new, rowid, old)).rowcount for rowid, old, new in changes)

    def done(self) -> bool:
        """Whether the file's mark (its ``user_version``) says the rewrite ran."""
        with self._lock:
            return int(self._conn().execute("PRAGMA user_version").fetchone()[0]) >= CARD_NOTES_VERSION

    def mark(self, counts: dict[str, int]) -> None:
        with self._lock:
            self._conn().execute("PRAGMA user_version = 1")  # CARD_NOTES_VERSION

    def names(self, keys: list[int]) -> list[str]:
        """Each chat's "space/chat id", by its row (a few: the chats that
        do not read)."""
        with self._lock:
            conn = self._conn()
            rows = [conn.execute("SELECT tenant_id, session_id FROM sessions WHERE rowid = ?", (key,)).fetchone()
                    for key in keys]
        return [f"{row[0] or OWNER_SPACE_ID}/{row[1]}" for row in rows if row is not None]


def _rewrite_card_notes(store: _PgChats | _SqliteChats) -> tuple[str, dict[str, int]]:
    """Store the stored chats' approval cards' notes as references (section
    15 I): chats written before kept a card's notes whole -- a forget's
    forms, a repository's settings -- and the past-chat search reads a
    chat's whole stored text.

    Every chat whose messages hold a card's notes, a batch at a time by key;
    each row only if it still holds what was read (a save in between wins:
    it stores references itself); only what a write changed is counted. The
    store's own mark ends it (:data:`CARD_NOTES_VERSION`,
    :data:`CARD_NOTES_KEY`): a restored store brings its own back.

    A chat whose messages hold a card's notes and do not decode is a
    WARNING, counted (``counts["unreadable"]``) and recorded beside the
    mark; the store is marked as done but for them, and each is alerted
    once with what the operator can do (``card_notes.note_unreadable_chats``;
    the recheck of 7edff6f32: the store stayed unmarked, and every start
    read them again and alerted them again).

    Returns ``("done", counts)`` (counts ``{}`` when nothing was left),
    ``("stopped", counts)`` when the store closed or the process began to
    stop (said; the next start goes on), or ``("failed", counts)`` when the
    store refused (a WARNING with the error; no mark)."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.safety.card_notes import note_unreadable_chats
    from kazma_core.shutdown import is_shutting_down

    counts = {"read": 0, "rewritten": 0}
    unreadable: list[Any] = []
    try:
        if store.done():
            return "done", {}
        after: Any = None
        while True:
            if is_shutting_down():
                raise _RewriteStoppedError
            rows = store.batch(after)
            if not rows:
                break
            changes = []
            for key, messages in rows:
                after = key
                counts["read"] += 1
                try:
                    new = _rewritten_messages(messages)
                except _UnreadableChatError:
                    counts["unreadable"] = counts.get("unreadable", 0) + 1
                    unreadable.append(key)
                    logger.warning("[SessionManager] a stored chat (%r) holds approval cards' notes and does "
                                   "not read as JSON: its notes may be whole, and it is not rewritten", key)
                    continue
                if new is not None:
                    changes.append((key, messages, new))
            if changes:
                counts["rewritten"] += store.write(changes)
        # Recorded (and alerted) before the mark: a failure or a stop in
        # between leaves the store unmarked, so a later start reads them
        # again, and the record keeps that from alerting twice (the final
        # review of 357452622: marked first, they were never recorded).
        note_unreadable_chats(store.names(unreadable), every=True)
        store.mark(counts)
    except _RewriteStoppedError:
        logger.info("[SessionManager] storing the chats' cards' notes as references stopped: the store is "
                    "closing (%d of %d chats rewritten); the next start goes on",
                    counts["rewritten"], counts["read"])
        return "stopped", counts
    except store_errors():
        logger.warning("[SessionManager] the stored chats' cards could not be rewritten to note references "
                       "(%d of %d chats rewritten); it is tried again", counts["rewritten"], counts["read"],
                       exc_info=True)
        return "failed", counts
    logger.info("[SessionManager] the stored chats keep their cards' notes as references: %d of %d chats "
                "rewritten", counts["rewritten"], counts["read"])
    return "done", counts


def _store_card_notes_now() -> tuple[str, dict[str, int]]:
    """One try of the start's rewrite: through the chat store when this
    process built it, else on a connection of its own -- a server nobody
    opened a chat on does not build the store for it (the recheck of
    2081c77fa: the start built it in a worker thread)."""
    from kazma_core.db.pg_helpers import use_postgres

    _retire_old_mark()
    manager = peek_session_manager()
    if manager is not None:
        return manager.store_card_notes_as_references()
    if use_postgres():
        return _rewrite_card_notes(_PgChats())
    path = _chat_store_path()
    if not os.path.exists(path):
        return "done", {}  # no chat was ever stored here
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(path, check_same_thread=False)
        apply_sqlite_pragmas(conn)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").fetchone() is None:
            return "done", {}
        held = conn
        return _rewrite_card_notes(_SqliteChats(lambda: held, threading.Lock()))
    except sqlite3.Error:
        logger.warning("[SessionManager] the chat store %s could not be opened to rewrite its cards' notes; "
                       "it is tried again", path, exc_info=True)
        return "failed", {}
    finally:
        if conn is not None:
            conn.close()


def _retire_old_mark() -> None:
    """The data-dir mark an earlier build wrote (``RETIRED_CHAT_NOTES_MARK``)
    goes: undeclared, the store registry would read it as the operator's own
    file and carry it (the recheck of aa691b366)."""
    from kazma_core.paths import data_dir

    try:
        (data_dir() / RETIRED_CHAT_NOTES_MARK).unlink(missing_ok=True)
    except OSError:
        logger.warning("[SessionManager] the retired mark %s could not be removed", RETIRED_CHAT_NOTES_MARK,
                       exc_info=True)


def _say_card_notes_keep_failing() -> None:
    """The alert after the start's last try failed (section 33). Chats it
    cannot read are alerted once each (``card_notes.note_unreadable_chats``)."""
    from kazma_core.observability.ops_alerts import alert

    alert(
        "chat.card_notes_unrewritten",
        "Stored chats still keep approval cards' notes whole: rewriting them failed.",
        f"{_CARD_NOTES_TRIES} tries at this start failed (the log has each error). A forget's forms and a "
        "repository's settings stay in those chats' stored text, which the past-chat search reads, until "
        "a start rewrites them.",
        severity="warn",
    )


async def store_card_notes_at_start() -> None:
    """Started once at the app's start (``spawn_background``): the stored
    chats' approval cards keep their notes as references
    (:func:`_rewrite_card_notes`), off the loop.

    A database that is away (a read-only start, section 44) is a WARNING and
    no try: the next start runs it. A try the store refuses is tried again,
    :data:`_CARD_NOTES_TRIES` in all, and then an alert says so. A stop
    ends it, said, with no alert."""
    from kazma_core.db.availability import is_away
    from kazma_core.shutdown import sleep_or_shutdown

    for attempt in range(1, _CARD_NOTES_TRIES + 1):
        if is_away():
            logger.warning("[SessionManager] the database is away: the stored chats' approval cards are "
                           "rewritten to note references at the next start")
            return
        status, _counts = await asyncio.to_thread(_store_card_notes_now)
        if status != "failed":
            return
        if attempt < _CARD_NOTES_TRIES and await sleep_or_shutdown(_CARD_NOTES_RETRY_S):
            return
    await asyncio.to_thread(_say_card_notes_keep_failing)


# ── Singleton accessor ──────────────────────────────────────────────

_session_manager: SessionManager | None = None
#: One build of the store: two first callers on two threads built two, and
#: one of them was lost with whatever it was given (the recheck of
#: 2081c77fa). Reentrant: a build that asks for the store waits for nothing.
_session_manager_lock = threading.RLock()


def _chat_store_path() -> str:
    """The file the process's chat store keeps its chats in (SQLite)."""
    try:
        from kazma_core.paths import data_dir
        db_path = str(data_dir() / "chat_sessions.db")
    except Exception:
        db_path = str(_paths_data_dir() / "chat_sessions.db")
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        db_path = str(_paths_data_dir() / "chat_sessions_test.db")
    return db_path


def get_session_manager() -> SessionManager:
    """Return the process-wide :class:`SessionManager` singleton, built once
    (under :data:`_session_manager_lock`).

    Both ``chat.py`` and ``sse_chat.py`` call this so they share the
    same underlying dict.
    """
    global _session_manager
    manager = _session_manager
    if manager is not None:
        return manager
    with _session_manager_lock:
        if _session_manager is None:
            _session_manager = SessionManager(db_path=_chat_store_path())
        return _session_manager


#: Per-process test DBs already scheduled for removal at exit, so repeated
#: reset_session_manager() calls register the path once rather than N times.
_test_db_cleanups: set[str] = set()


def _register_test_db_cleanup(path: str) -> None:
    """Unlink this process's test DB on exit, so pid files do not accumulate."""
    if path in _test_db_cleanups:
        return
    _test_db_cleanups.add(path)

    import atexit

    def _cleanup(p: str = path) -> None:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(p + suffix)
            except OSError:
                pass

    atexit.register(_cleanup)


def reset_session_manager() -> SessionManager:
    """Reset the singleton and return a fresh instance (for tests)."""
    global _session_manager
    if _session_manager is not None and getattr(_session_manager, "_conn", None) is not None:
        try:
            _session_manager._conn.close()
        except Exception as exc:
            logging.getLogger(__name__).debug("session manager close: %s", exc)
    if _session_manager is not None and getattr(_session_manager, "_spool", None) is not None:
        # Open, the file cannot be removed on Windows and the next instance
        # would inherit this one's spooled sessions.
        _session_manager._spool.close()
        _session_manager._spool = None

    try:
        from kazma_core.paths import data_dir
        db_path = str(data_dir() / "chat_sessions.db")
    except Exception:
        db_path = str(_paths_data_dir() / "chat_sessions.db")
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        # Per-PROCESS, not one shared file (2026-09-16).
        #
        # scripts/fast_test.py runs four pytest processes in parallel from the
        # same cwd. With a single hardcoded "kazma-data/chat_sessions_test.db"
        # they all resolve the SAME file and each one removes and recreates
        # it -- so one process unlinks it while another holds it open, and
        # SQLite raises "disk I/O error". set_session_manager() below already
        # documents this as a known flake family and exists to avoid it, but
        # reset_session_manager() kept the shared path, so every test that
        # calls it DIRECTLY (rather than going through set_session_manager)
        # was still exposed. Seen in CI twice on the same file:
        # tests/test_model_selection_pipeline.py, 29 errors at fixture setup,
        # on a run whose suite was otherwise 8976 passed / 0 failed.
        #
        # The pid suffix makes concurrent chunks disjoint; honouring data_dir
        # keeps KAZMA_DATA_DIR isolation working for callers that set it.
        from kazma_core.paths import data_dir

        _test_dir = str(data_dir())
        db_path = os.path.join(_test_dir, f"chat_sessions_test_{os.getpid()}.db")
        from kazma_ui.session_spool import spool_path_for

        for _path in (db_path, spool_path_for(db_path)):
            if os.path.exists(_path):
                try:
                    os.remove(_path)
                except OSError as exc:
                    logging.getLogger(__name__).debug("test session db remove: %s", exc)
            _register_test_db_cleanup(_path)

    _session_manager = SessionManager(db_path=db_path)
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            with _session_manager._conn:
                _session_manager._conn.execute("DELETE FROM sessions")
            _session_manager._sessions.clear()
        except Exception as exc:
            logging.getLogger(__name__).debug("test session clear: %s", exc)
    return _session_manager


def peek_session_manager() -> "SessionManager | None":
    """Return the live singleton WITHOUT creating one (None if not yet made).

    Test harnesses capture-and-restore via this + :func:`set_session_manager`.
    """
    return _session_manager


def set_session_manager(manager: SessionManager | None) -> None:
    """Install (or drop, with ``None``) the process-wide singleton.

    Mirrors ``config_store.set_config_store``: lets the root test conftest
    point every suite at a per-test isolated DB instead of the SHARED
    ``chat_sessions_test.db`` under the repo cwd — concurrent pytest chunk
    processes each deleting/recreating that one file mid-statement is the
    Windows "disk I/O error" flake family. The previous instance is NOT
    closed here; callers own its lifecycle.
    """
    global _session_manager
    with _session_manager_lock:
        _session_manager = manager
