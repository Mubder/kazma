"""LangGraph SQLite checkpointer factory with per-thread locking.

Produces an AsyncSqliteSaver from langgraph-checkpoint-sqlite,
wrapped in a CheckpointManager that prevents race conditions
during concurrent state writes to the same thread.

Usage:
    manager = await create_checkpoint_manager()
    graph = builder.compile(checkpointer=manager)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from typing import Any

import aiosqlite
from langchain_core.runnables import RunnableConfig
from kazma_core.checkpoint_serde import kazma_checkpoint_serde
from kazma_core.config_store import apply_sqlite_pragmas_async
from kazma_core.spaces import threads as _threads
from kazma_core.spaces.row_work import listing_space, statements_of
from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound, current_scope, spaces_enforced
from kazma_core.tenant_context import get_current_tenant_id
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

logger = logging.getLogger(__name__)

#: Each thread's newest root checkpoint and how many it keeps, newest first.
#: LangGraph ids are uuid6, which sort by time: ordering by id is ordering by
#: last activity.
_NEWEST_PER_THREAD_PG = """
    SELECT thread_id, checkpoint_id, steps FROM (
        SELECT thread_id, checkpoint_id,
               ROW_NUMBER() OVER (PARTITION BY thread_id ORDER BY checkpoint_id DESC) AS rn,
               COUNT(*) OVER (PARTITION BY thread_id) AS steps
        FROM checkpoints
        WHERE checkpoint_ns = ''
    ) newest
    WHERE rn = 1
    ORDER BY checkpoint_id DESC
    LIMIT %s
"""
_NEWEST_PER_THREAD_SQLITE = _NEWEST_PER_THREAD_PG.replace("%s", "?")

#: The same listing held to one space's threads, on a table that holds every
#: space's (Spaces S1-08). The filter is part of the statement, before the
#: limit: filtered afterwards, a space whose chats are older than the newest
#: ``limit`` threads of the table got a short or an empty list. ``{held}`` is
#: ``IN`` for a list of the space's own threads and ``NOT IN`` for a list of
#: every other space's (the owner's space: ``spaces.threads.space_threads``).
#: Postgres takes the ids as one array; SQLite as one JSON text.
_NEWEST_OF_THREADS_PG = _NEWEST_PER_THREAD_PG.replace(
    "WHERE checkpoint_ns = ''", "WHERE checkpoint_ns = '' AND {pg_held}"
)
_NEWEST_OF_THREADS_SQLITE = _NEWEST_PER_THREAD_SQLITE.replace(
    "WHERE checkpoint_ns = ''", "WHERE checkpoint_ns = '' AND {sqlite_held}"
)
_HELD = {
    True: {"pg_held": "thread_id = ANY(%s::text[])",
           "sqlite_held": "thread_id IN (SELECT value FROM json_each(?))"},
    False: {"pg_held": "NOT (thread_id = ANY(%s::text[]))",
            "sqlite_held": "thread_id NOT IN (SELECT value FROM json_each(?))"},
}

__all__ = [
    "CheckpointManager",
    "create_checkpointer",
    "create_checkpoint_manager",
]

# Maximum number of per-thread locks retained in memory.  When exceeded
# the least-recently-used lock is evicted (LRU via OrderedDict).
_MAX_THREAD_LOCKS = 10_000


class CheckpointManager(BaseCheckpointSaver):
    """Thread-safe wrapper around AsyncSqliteSaver.

    Prevents race conditions during concurrent writes to the same
    thread_id by acquiring a per-thread asyncio.Lock before save.

    The internal ``_locks`` dict is bounded by ``max_locks`` (default
    10 000).  When the limit is exceeded the least-recently-used lock
    entry is evicted using an :class:`~collections.OrderedDict`
    (``move_to_end`` on access, ``popitem(last=False)`` on overflow).

    Args:
        saver:     The underlying AsyncSqliteSaver instance.
        max_locks: Maximum number of per-thread locks to retain.
    """

    def __init__(self, saver: AsyncSqliteSaver, max_locks: int = _MAX_THREAD_LOCKS) -> None:
        super().__init__(serde=getattr(saver, "serde", None))
        self._saver = saver
        self._locks: OrderedDict[str, asyncio.Lock] = OrderedDict()
        self._max_locks = max_locks
        self._tenant_savers: dict[str, AsyncSqliteSaver] = {}
        self._saver_lock = asyncio.Lock()
        # Set when the saver came from the shared pool — close() releases
        # instead of closing (audit M-G5).
        self._shared_db_path: str | None = None

    async def _get_saver(self) -> AsyncSqliteSaver:
        """The saver of the space this work is bound to, as before Spaces:
        the owner's file for the owner's space and for work that bound
        nothing, else the space's own ``checkpoints_{space}.db``."""
        return await self._saver_of(get_current_tenant_id() or OWNER_SPACE_ID)

    def _shared_table(self) -> bool:
        """True on Postgres: one table holds every thread's checkpoints."""
        return "Postgres" in type(self._saver).__name__

    @staticmethod
    def _asked_space() -> str | None:
        """The space this work is bound to, or None when it bound nothing."""
        scope = current_scope()
        if scope is not None:
            return scope.space_id
        return (get_current_tenant_id() or "").strip() or None

    @staticmethod
    async def _home(thread_id: str) -> tuple[str, bool]:
        """The space a thread belongs to and whether a record says so
        (``spaces.threads.recorded_home``), from memory when the record is
        known, else read in a thread."""
        known = _threads.known_space(thread_id)
        if known is not None:
            return known, True
        return await asyncio.to_thread(_threads.recorded_home, thread_id)

    async def _open(self, thread_id: str | None, *, write: bool = False) -> Any | None:
        """The saver of :meth:`_opened`, without its space."""
        return (await self._opened(thread_id, write=write))[0]

    @staticmethod
    @contextlib.contextmanager
    def _door(space: str | None) -> Iterator[None]:
        """The database door of a saver call: the space its statements are in
        (``row_work.statements_of``), or none while Spaces is not enforced."""
        if not space:
            yield
            return
        with statements_of(space):
            yield

    async def _opened(self, thread_id: str | None, *, write: bool = False) -> tuple[Any | None, str | None]:
        """The saver *thread_id* is read or written in, and the space its
        statements are in (Spaces S4-01 step 4): the thread's own, whoever
        asks, so the rows a write makes are stamped with it and, once the
        second lock is armed, a read sees that space's rows only; the bound
        space (or the owner's) for a call that names no thread; None while
        Spaces is not enforced, as before. The saver is None for a read this
        work may not make (the thread is another space's: it reads as a
        thread with no checkpoints). A refused write raises.

        An install that does not enforce Spaces takes the bound tenant's
        saver, exactly as before. One that does follows the THREAD (Spaces
        S1-08): its checkpoints live in its own space, whoever asks, and a
        request bound to another space is refused. On Postgres the table is
        shared and keyed by thread only, so the thread's record is what keeps
        two spaces apart; on SQLite each space also has its own file.
        """
        if not spaces_enforced():
            return await self._get_saver(), None
        if not thread_id:
            # A listing or a clear names no thread: the space it said or is
            # bound to (``row_work.listing_space``), its saver and its door;
            # the install's door is None (the owner's file, or the shared
            # table: a listing walks every space's, :meth:`alist`). Nothing
            # said is refused (NoSpaceBound), never the owner's.
            listed = listing_space()
            return await self._saver_of(listed or OWNER_SPACE_ID), listed
        asked = self._asked_space()
        home, recorded = await self._home(str(thread_id))
        if asked is not None and asked != home:
            if write:
                raise _threads.ThreadInAnotherSpace(
                    "this chat belongs to another space: its state can only be changed there"
                )
            if await self._read_crosses(str(thread_id), home, recorded=recorded):
                logger.warning("[Checkpoint] a read of thread %s was refused: it is another space's",
                               str(thread_id)[:12])
            return None, None
        return await self._saver_of(home), home

    async def _read_crosses(self, thread_id: str, home: str, *, recorded: bool) -> bool:
        """Whether a refused read of *thread_id* reached another space's chat:
        one recorded there (*recorded*: what :meth:`_home` read, never the
        memo asked again -- a full memo is cleared, and a crossing was then
        said at DEBUG; the S4-09 review), or one with no record (from before
        Spaces, the owner's: N19) whose home already holds its state.

        A thread with neither is a new chat of the asker's own space whose
        first turn has not recorded it yet: the reads its request makes
        before that turn (the card checks, the turn's messages) find nothing
        either way, and are no crossing. Said as a WARNING on every first
        turn of every member's chat, 556 times in a 28-minute soak (S4-09),
        it drowned the real ones. Asked only on a refused read; a home that
        cannot be read is said as a crossing."""
        if recorded:
            return True
        from kazma_core.db.pg_helpers import store_errors

        try:
            saver = await self._saver_of(home)
            with self._door(home):
                held = await saver.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        except store_errors():  # unknown is said, never taken for a new chat
            logger.warning("[Checkpoint] thread %s: its home's state could not be read", thread_id[:12],
                           exc_info=True)
            return True
        if held is None:
            logger.debug("[Checkpoint] thread %s has no record and no state yet: a new chat, read as empty",
                         thread_id[:12])
            return False
        return True

    async def _saver_of(self, tenant_id: str) -> AsyncSqliteSaver:
        """The saver of one space: the shared table on Postgres (once Spaces
        is enforced), the owner's file, or the space's own file."""
        if tenant_id == OWNER_SPACE_ID or (self._shared_table() and spaces_enforced()):
            return self._saver

        # The space's own file: one rule for its name (paths.space_checkpoints_db,
        # audit M-G3), which a moved space's chats arrive in too (S4-06).
        async with self._saver_lock:
            if tenant_id not in self._tenant_savers:
                # Under data_dir(), not the literal "kazma-data" relative to
                # the process CWD: started from another directory, a tenant's
                # checkpoints landed where neither backup nor migration looks
                # (the same bug already fixed for checkpoints.db below, and in
                # knowledge / bookmarks / documents; now a gate in
                # tests/test_store_registry.py).
                from kazma_core.paths import space_checkpoints_db

                db_path = space_checkpoints_db(tenant_id)
                db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = await aiosqlite.connect(str(db_path))
                await apply_sqlite_pragmas_async(conn)

                # The one strict serializer (kazma_core/checkpoint_serde.py).
                saver = AsyncSqliteSaver(conn, serde=kazma_checkpoint_serde())
                await saver.setup()
                self._tenant_savers[tenant_id] = saver
                # Bound the saver cache (audit M-G3): one open SQLite
                # connection per tenant, never evicted, used to grow without
                # limit under per-user tenants. Keep the most recent 32.
                while len(self._tenant_savers) > 32:
                    oldest = next(iter(self._tenant_savers))
                    if oldest == tenant_id:
                        break
                    dropped = self._tenant_savers.pop(oldest, None)
                    if dropped is not None:
                        try:
                            await dropped.conn.close()
                        except Exception:
                            pass
                logger.info("[Checkpoint] Dynamic CheckpointManager created for tenant %s at %s", tenant_id, db_path)

            return self._tenant_savers[tenant_id]

    def _get_lock(self, thread_id: str) -> asyncio.Lock:
        """Get or create a lock for a specific thread_id.

        Uses LRU ordering: existing entries are moved to the end
        (most-recently-used) and the oldest entry is evicted when the
        bound is exceeded. Locks that are currently held are never evicted.
        """
        lock = self._locks.get(thread_id)
        if lock is not None:
            # LRU: mark as most-recently-used.
            self._locks.move_to_end(thread_id)
            return lock
        lock = asyncio.Lock()
        self._locks[thread_id] = lock
        # Evict oldest non-held entries when the bound is exceeded.
        while len(self._locks) > self._max_locks:
            evicted = False
            for key in list(self._locks.keys()):
                if not self._locks[key].locked():
                    self._locks.pop(key)
                    evicted = True
                    break
            if not evicted:
                break  # All held — keep growing rather than breaking exclusion
        return lock

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        """Save a checkpoint with per-thread locking.

        Extracts thread_id from config["configurable"]["thread_id"]
        and acquires the corresponding lock before writing.
        """
        thread_id = config.get("configurable", {}).get("thread_id", "default")
        lock = self._get_lock(thread_id)

        async with lock:
            saver, space = await self._opened(self._thread_of(config), write=True)
            with self._door(space):
                return await saver.aput(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        """Save pending writes with per-thread locking."""
        thread_id = config.get("configurable", {}).get("thread_id", "default")
        lock = self._get_lock(thread_id)

        async with lock:
            saver, space = await self._opened(self._thread_of(config), write=True)
            with self._door(space):
                await saver.aput_writes(config, writes, task_id, task_path)

    @staticmethod
    def _thread_of(config: Any) -> str | None:
        """The thread a config names, or None (the lock's ``"default"`` is not one)."""
        thread_id = ((config or {}).get("configurable") or {}).get("thread_id")
        return str(thread_id) if thread_id else None

    async def aget(self, config: dict[str, Any]) -> Any:
        """Retrieve a checkpoint (read-only, no lock needed)."""
        saver, space = await self._opened(self._thread_of(config))
        if saver is None:
            return None
        with self._door(space):
            return await saver.aget(config)

    async def aget_tuple(self, config: dict[str, Any]) -> Any:
        """Retrieve a checkpoint tuple."""
        saver, space = await self._opened(self._thread_of(config))
        if saver is None:
            return None
        with self._door(space):
            return await saver.aget_tuple(config)

    async def alist(
        self,
        config: dict[str, Any] | None,
        *,
        filter: dict[str, Any] | None = None,
        before: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> Any:
        """The caller's tenant's checkpoints, newest first: the saver's own
        listing. Without it the base class raised NotImplementedError, and the
        start-up pass that continues turns a restart cut off
        (``kazma_ui.turn_resume``) failed on every boot of the live server
        (2026-11-06), which hands it this manager, not the saver."""
        named = self._thread_of(config)
        saver, space = await self._opened(named)
        if saver is None:
            return
        if named is None and space is None and spaces_enforced() and not self._shared_table():
            # The install's listing (a start's scan of cut turns): every
            # space's file, not the owner's alone.
            async for item in self._every_space(config, filter=filter, before=before, limit=limit):
                yield item
            return
        # A listing over every thread of a shared table shows a space its
        # own threads only. The space's threads are asked once.
        only = space if (named is None and self._filters_by_thread()) else None
        if only is None:
            rows = saver.alist(config, filter=filter, before=before, limit=limit)
            async for item in self._each_in(rows, space):
                yield item
            return
        mine = await self._threads_of(only)
        shown = 0
        # The saver's own limit counts every space's rows: it is applied here,
        # to the rows this space is shown.
        async for item in self._each_in(saver.alist(config, filter=filter, before=before), space):
            listed = self._thread_of(getattr(item, "config", None))
            if listed is None or not mine(listed):
                continue
            yield item
            shown += 1
            if limit is not None and shown >= limit:
                return

    async def _every_space(self, config: Any, *, filter: dict[str, Any] | None, before: dict[str, Any] | None,
                           limit: int | None) -> Any:
        """Every space's checkpoints on SQLite, newest first: the owner's
        file and each space's own that is there (none is made by a listing).
        Each file's newest *limit* are read, then merged by checkpoint id
        (uuid6: by time). For the install's door only."""
        from kazma_core.paths import space_checkpoints_db
        from kazma_core.spaces import identity

        def _spaces() -> list[str]:
            known = identity.read_registry().get("spaces") or {}
            return [s for s in sorted(known) if s != OWNER_SPACE_ID and space_checkpoints_db(s).is_file()]

        items: list[Any] = []
        for space in [OWNER_SPACE_ID, *await asyncio.to_thread(_spaces)]:
            saver = await self._saver_of(space)
            async for item in saver.alist(config, filter=filter, before=before, limit=limit):
                items.append(item)
        items.sort(key=lambda item: str(((getattr(item, "config", None) or {}).get("configurable") or {})
                                        .get("checkpoint_id") or ""), reverse=True)
        for item in items[:limit] if limit is not None else items:
            yield item

    @classmethod
    async def _each_in(cls, rows: Any, space: str | None) -> Any:
        """*rows* (the saver's listing), each step taken in *space*'s door
        and the door given back before the row is handed on: a door held
        across a ``yield`` would stay in force in the consumer between rows
        and after a ``break`` (S4-01 review M5). The listing's checkout is
        made, in its space, at its first step."""
        it = rows.__aiter__()
        try:
            while True:
                with cls._door(space):
                    try:
                        item = await it.__anext__()
                    except StopAsyncIteration:
                        return
                yield item
        finally:
            aclose = getattr(it, "aclose", None)
            if aclose is not None:
                await aclose()

    @staticmethod
    async def _threads_of(space_id: str) -> Any:
        """A test "is this thread the space's?", from one read of the thread
        record store (``spaces.threads.space_threads``), off the loop."""
        own, ids = await asyncio.to_thread(_threads.space_threads, space_id)
        held = frozenset(ids)
        return (lambda thread_id: thread_id in held) if own else (lambda thread_id: thread_id not in held)

    def _filters_by_thread(self) -> bool:
        """True when one table holds several spaces' threads and Spaces is
        enforced: a listing or a clear must then go thread by thread."""
        return spaces_enforced() and self._shared_table()

    async def adelete_thread(self, thread_id: str) -> None:
        """Delete all checkpoints for a thread."""
        lock = self._get_lock(thread_id)
        async with lock:
            saver, space = await self._opened(str(thread_id) if thread_id else None, write=True)
            if hasattr(saver, "adelete_thread"):
                with self._door(space):
                    await saver.adelete_thread(thread_id)

    @staticmethod
    async def _thread_ids(saver: Any) -> list[str]:
        """Every thread that has a checkpoint in *saver*'s table."""
        query = "SELECT DISTINCT thread_id FROM checkpoints"
        conn = getattr(saver, "conn", None)
        if conn is None:
            return []
        if "Postgres" in type(saver).__name__:
            async with conn.connection() as held:  # type: ignore[union-attr]
                async with held.cursor() as cur:  # type: ignore[union-attr]
                    await cur.execute(query)
                    return [str(r["thread_id"] if isinstance(r, dict) else r[0])
                            for r in await cur.fetchall()]
        cursor = await conn.execute(query)
        return [str(row[0]) for row in await cursor.fetchall()]

    async def adelete_all_threads(self) -> int:
        """Delete every checkpoint thread. Returns how many threads were removed.

        Postgres and SQLite do not share a placeholder or a connection type.
        A raw ``DELETE … ?`` against the Postgres pool is what made the
        dashboard clear-all route return 500 on a Postgres install.
        """
        saver, only = await self._opened(None, write=True)
        if spaces_enforced() and only is None:
            raise NoSpaceBound("clearing every chat is a space's act: the install's door clears none")
        tables = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
        if self._filters_by_thread():
            # One table, several spaces: only the bound space's threads go.
            is_mine = await self._threads_of(only)
            mine = [t for t in await self._thread_ids(saver) if t and is_mine(t)]
            for thread_id in mine:
                await saver.adelete_thread(thread_id)
            return len(mine)
        if "Postgres" in type(saver).__name__:
            pool = getattr(saver, "conn", None)
            if pool is None:
                return 0
            async with pool.connection() as conn:  # type: ignore[union-attr]
                async with conn.cursor() as cur:  # type: ignore[union-attr]
                    await cur.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints")
                    row = await cur.fetchone()
                    if isinstance(row, dict):
                        count = int(next(iter(row.values()), 0) or 0)
                    else:
                        count = int(row[0] if row else 0)
                    for table in tables:
                        await cur.execute(f"DELETE FROM {table}")
            return count

        conn = saver.conn if hasattr(saver, "conn") else None
        if conn is None:
            return 0
        cursor = await conn.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints")
        row = await cursor.fetchone()
        count = int(row[0] if row else 0)
        for table in tables:
            try:
                await conn.execute(f"DELETE FROM {table}")
            except Exception:
                if table == "checkpoints":
                    raise
                logger.debug("[Checkpoint] skip missing table %s", table, exc_info=True)
        await conn.commit()
        return count

    async def setup(self) -> None:
        """Initialize the underlying saver."""
        await self._saver.setup()

    @property
    def conn(self) -> Any:
        """Expose the underlying connection."""
        if spaces_enforced():
            tenant_id = listing_space() or OWNER_SPACE_ID  # nothing said: NoSpaceBound
        else:
            tenant_id = get_current_tenant_id() or OWNER_SPACE_ID
        if tenant_id == OWNER_SPACE_ID:
            return self._saver.conn if hasattr(self._saver, "conn") else None
        saver = self._tenant_savers.get(tenant_id)
        return saver.conn if saver and hasattr(saver, "conn") else None

    async def close(self) -> None:
        """Close the underlying database connection.

        A SHARED saver (default checkpoints.db via checkpoints_shared) is
        RELEASED, not closed — the process-wide cache keeps serving it to
        other holders (audit M-G5); the connection closes only when the
        last holder releases. Owned/tenant savers close directly.
        """
        if getattr(self, "_shared_db_path", None):
            try:
                from kazma_core.checkpoints_shared import release_shared_checkpoints

                await release_shared_checkpoints(self._shared_db_path)
            except Exception:
                logger.debug("[Checkpoint] shared release failed", exc_info=True)
            self._shared_db_path = None
        elif hasattr(self._saver, "conn") and self._saver.conn:
            await self._saver.conn.close()
        for saver in self._tenant_savers.values():
            if hasattr(saver, "conn") and saver.conn:
                try:
                    await saver.conn.close()
                except Exception:
                    pass
        self._tenant_savers.clear()

    async def list_checkpoints(self, limit: int = 50) -> list[dict[str, Any]]:
        """List checkpointed threads, newest activity first.

        One row per thread: its newest checkpoint, how many checkpoints it
        keeps (``steps``), when the newest was saved (``last_activity``,
        ISO-8601, read from the uuid6 id -- the checkpoint's own ``ts`` when
        the id is not one), and ``message_count``: the messages inside the
        newest checkpoint, or ``None`` when the checkpoint does not carry
        them. The Postgres saver keeps messages in ``checkpoint_blobs``, so
        there it is always ``None``; the Dashboard takes the count from the
        chat instead. It used to report 0 for every thread (live
        2026-09-28: 50 rows of "0 messages, created -").

        Only the root graph's checkpoints count (``checkpoint_ns = ''``).
        """
        saver, listed = await self._opened(None)
        if spaces_enforced() and listed is None:
            raise NoSpaceBound("the list of chats' checkpoints is a space's: the install's door lists none")
        saver_type = type(saver).__name__

        # ── Postgres backend ──────────────────────────────────────────
        if "Postgres" in saver_type:
            if self._filters_by_thread() and (only := listed) is not None:
                # One table, several spaces: the bound space's threads only,
                # chosen by the statement itself.
                own, ids = await asyncio.to_thread(_threads.space_threads, only)
                return await self._list_checkpoints_postgres(
                    saver, limit, query=_NEWEST_OF_THREADS_PG.format(**_HELD[own]), threads=ids,
                )
            return await self._list_checkpoints_postgres(saver, limit)

        # ── SQLite backend (default) ──────────────────────────────────
        conn = saver.conn if hasattr(saver, "conn") else None
        if conn is None:
            logger.warning(
                "[Checkpoint] list_checkpoints: saver has no conn (type=%s)",
                saver_type,
            )
            return []
        # One table, several spaces (never a SQLite install's own layout,
        # where each space has its file; kept so the rule is one rule).
        only = listed if self._filters_by_thread() else None
        try:
            if only is not None:
                own, ids = await asyncio.to_thread(_threads.space_threads, only)
                cursor = await conn.execute(
                    _NEWEST_OF_THREADS_SQLITE.format(**_HELD[own]), (json.dumps(ids), limit)
                )
            else:
                cursor = await conn.execute(_NEWEST_PER_THREAD_SQLITE, (limit,))
            rows = await cursor.fetchall()
            results: list[dict[str, Any]] = []
            for thread_id, checkpoint_id, steps in rows:
                checkpoint: dict[str, Any] | None = None
                try:
                    blob_cursor = await conn.execute(
                        "SELECT type, checkpoint FROM checkpoints "
                        "WHERE thread_id = ? AND checkpoint_ns = '' AND checkpoint_id = ? LIMIT 1",
                        (thread_id, checkpoint_id),
                    )
                    blob_row = await blob_cursor.fetchone()
                    if blob_row and blob_row[1]:
                        checkpoint = self._decode_checkpoint(blob_row[1], blob_row[0], saver)
                except Exception as exc:
                    logger.debug("Checkpoint blob decode failed for thread %s: %s", thread_id, exc)
                results.append(self._thread_row(thread_id, checkpoint_id, steps, checkpoint))
            return results
        except Exception:
            logger.warning("[Checkpoint] list_checkpoints query failed", exc_info=True)
            return []

    async def _list_checkpoints_postgres(
        self, saver: Any, limit: int, *, query: str = _NEWEST_PER_THREAD_PG,
        threads: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Postgres variant of list_checkpoints using the AsyncConnectionPool.

        The ``AsyncPostgresSaver`` stores its pool in ``saver.conn`` (an
        ``AsyncConnectionPool``). The ``checkpoint`` column is JSONB, which
        psycopg hands back already parsed.
        """
        pool = saver.conn if hasattr(saver, "conn") else None
        if pool is None:
            return []
        try:
            async with pool.connection() as conn:  # type: ignore[union-attr]
                async with conn.cursor() as cur:  # type: ignore[union-attr]
                    await cur.execute(query, (limit,) if threads is None else (threads, limit))
                    rows = await cur.fetchall()

                results: list[dict[str, Any]] = []
                for row in rows:
                    # psycopg dict_row returns dict; a plain cursor a tuple.
                    if isinstance(row, dict):
                        thread_id, checkpoint_id, steps = row["thread_id"], row["checkpoint_id"], row["steps"]
                    else:
                        thread_id, checkpoint_id, steps = row[0], row[1], row[2]
                    checkpoint: dict[str, Any] | None = None
                    try:
                        async with conn.cursor() as bcur:  # type: ignore[union-attr]
                            await bcur.execute(
                                "SELECT checkpoint FROM checkpoints "
                                "WHERE thread_id = %s AND checkpoint_ns = '' AND checkpoint_id = %s LIMIT 1",
                                (thread_id, checkpoint_id),
                            )
                            blob_row = await bcur.fetchone()
                        blob = blob_row.get("checkpoint") if isinstance(blob_row, dict) else (blob_row[0] if blob_row else None)
                        if isinstance(blob, memoryview):
                            blob = bytes(blob)
                        if blob:
                            checkpoint = self._decode_checkpoint(blob)
                    except Exception as exc:
                        logger.debug("Checkpoint blob decode failed for thread %s: %s", thread_id, exc)
                    results.append(self._thread_row(thread_id, checkpoint_id, steps, checkpoint))
                return results
        except Exception:
            logger.warning("[Checkpoint] list_checkpoints (postgres) query failed", exc_info=True)
            return []

    @staticmethod
    def _thread_row(
        thread_id: str, checkpoint_id: Any, steps: Any, checkpoint: dict[str, Any] | None
    ) -> dict[str, Any]:
        """One ``list_checkpoints`` row from the newest checkpoint of a thread."""
        from datetime import UTC, datetime

        from kazma_core.checkpoint_retention import checkpoint_time

        last_activity = ""
        born = checkpoint_time(str(checkpoint_id))
        if born is not None:
            last_activity = datetime.fromtimestamp(born, UTC).isoformat()
        elif checkpoint and isinstance(checkpoint.get("ts"), str):
            last_activity = checkpoint["ts"]
        message_count: int | None = None
        if checkpoint:
            messages = (checkpoint.get("channel_values") or {}).get("messages")
            if isinstance(messages, list):
                message_count = len(messages)
        return {
            "thread_id": thread_id,
            "checkpoint_id": str(checkpoint_id),
            "steps": int(steps or 0),
            "last_activity": last_activity,
            "message_count": message_count,
        }

    @staticmethod
    def _decode_checkpoint(
        blob: Any, type_: str | None = None, saver: Any = None
    ) -> dict[str, Any] | None:
        """A stored checkpoint as a dict, or ``None`` when it cannot be read.

        Postgres JSONB arrives parsed. SQLite stores what the saver's own
        serializer wrote, tagged by the row's ``type`` column, so the saver's
        serde reads it back (``loads_typed``); LangGraph's ``ormsgpack`` is
        the fallback for a row with no type, JSON for very old files. It
        used to ``import msgpack`` -- a package neither Kazma nor LangGraph
        depends on, present on the dev machine through ``locust`` only -- so
        on CI every count was ``None`` (2026-09-28).
        """
        if isinstance(blob, dict):
            return blob
        serde = getattr(saver, "serde", None)
        if serde is not None and type_:
            try:
                data = serde.loads_typed((str(type_), blob))
                if isinstance(data, dict):
                    return data
            except (ValueError, TypeError, KeyError) as exc:
                logger.debug("Checkpoint serde decode failed (type=%s): %s", type_, exc)
        try:
            import ormsgpack

            data = ormsgpack.unpackb(blob)
        except Exception:
            try:
                import json

                data = json.loads(blob if isinstance(blob, str) else blob.decode("utf-8", errors="replace"))
            except Exception:
                return None
        return data if isinstance(data, dict) else None

    @property
    def active_locks(self) -> int:
        """Number of thread locks currently held."""
        return len(self._locks)


async def create_checkpoint_manager(
    path: str | None = None,
    *,
    backend: str | None = None,
) -> CheckpointManager:
    """Create and initialize a CheckpointManager with per-thread locking.

    Backend:
      * Postgres when ``KAZMA_DATABASE_URL`` is set (requires
        ``langgraph-checkpoint-postgres`` + ``psycopg``).
      * SQLite otherwise (``path``).
      * ``backend="sqlite"``: the file at *path* whatever the address says --
        a caller that names its own store (a test's world, which the
        Postgres job runs with ``KAZMA_DATABASE_URL`` set).

    A refusal (Spaces enforced) raises: the start fails with the reason, never
    on an empty SQLite state.

    Returns:
        Initialized CheckpointManager ready for graph.compile(checkpointer=...).
    """
    # ── Postgres checkpointer (multi-replica) ──────────────────────
    from kazma_core.db.pg_helpers import no_other_store_on_refusal, use_postgres

    if backend not in (None, "sqlite"):
        raise ValueError(f"a checkpoint store is Postgres (as set up) or sqlite, not {backend!r}")
    if backend is None and use_postgres():
        try:
            from kazma_core.checkpoints_pg import CHAT_APPS_POOL_MAX, open_postgres_checkpointer
            from kazma_core.db.backend import get_database_url

            saver = await open_postgres_checkpointer(get_database_url() or "", max_size=CHAT_APPS_POOL_MAX)
            manager = CheckpointManager(saver)  # type: ignore[arg-type]
            logger.info(
                "[Checkpoint] CheckpointManager using AsyncPostgresSaver (multi-replica)"
            )
            return manager
        except ImportError as exc:
            logger.warning(
                "[Checkpoint] Postgres URL set but langgraph-checkpoint-postgres "
                "unavailable (%s) — falling back to SQLite. "
                "pip install -e '.[postgres]'",
                exc,
            )
        except Exception as exc:
            no_other_store_on_refusal(exc, "[Checkpoint]")
            logger.exception(
                "[Checkpoint] AsyncPostgresSaver failed (%s) — SQLite fallback",
                exc,
            )

    # ── SQLite checkpointer (default) ──────────────────────────────
    # Resolve the default here, not in the signature. It was the literal
    # "kazma-data/checkpoints.db", which is relative to the process CWD and
    # blind to KAZMA_DATA_DIR — a service with a different WorkingDirectory
    # silently opened, or created, a different checkpoints database.
    if path is None:
        from kazma_core.paths import checkpoints_db

        path = str(checkpoints_db())

    # Route through the process-wide shared saver (audit M-G5) so the
    # server graphs and KazmaAgent.run() never hold two independent
    # writers on the same checkpoints.db; CheckpointManager adds the
    # per-thread logical locks on top.
    from kazma_core.checkpoints_shared import (
        get_shared_sqlite_saver,
        retain_shared_checkpoints,
    )

    saver = await get_shared_sqlite_saver(str(path))
    # Lifetime retention (audit M-G5): the server's CheckpointManager holds
    # this saver for the process lifetime and never releases — transient
    # holders (KazmaAgent) can release without closing it out from under
    # the live graphs. close() releases this retention.
    retain_shared_checkpoints(str(path))

    manager = CheckpointManager(saver)
    manager._shared_db_path = str(path)
    logger.info("[Checkpoint] CheckpointManager initialized at %s (per-thread locking)", path)
    return manager


# Backward-compatible alias
async def create_checkpointer(
    path: str | None = None,
) -> CheckpointManager:
    """Alias for create_checkpoint_manager (backward compatibility).

    ``None`` passes through so the default is resolved in exactly one place —
    ``create_checkpoint_manager`` — rather than duplicated into this signature,
    where it was a CWD-relative literal.
    """
    return await create_checkpoint_manager(path)
