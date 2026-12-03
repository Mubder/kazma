"""Process-wide psycopg connection pool for shared Kazma state.

Used when ``KAZMA_DATABASE_URL`` points at Postgres. Safe for multiple
uvicorn workers / replicas; SQLite must not be used for multi-replica.
"""

from __future__ import annotations

import atexit
import logging
import re
import threading
import time
import weakref
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from kazma_core.db import availability as _availability
from kazma_core.db import row_security, second_lock, space_doors
from kazma_core.db.backend import get_database_url, is_postgres, require_postgres_driver
from kazma_core.spaces.row_work import install_statements

__all__ = ["PostgresPool", "close_at_exit", "get_postgres_pool", "pool_connection_kwargs",
           "reset_postgres_pool", "shared_pool_max"]

logger = logging.getLogger(__name__)

_pool: PostgresPool | None = None
_lock = threading.Lock()
#: A missing driver is said once a process, not on every boot-wait try.
_driver_missing_said = False

#: Seconds a new connection may take before psycopg gives up and the pool
#: retries (with its own backoff). psycopg's default is 130.
_CONNECT_TIMEOUT_S = 5

#: The psycopg pools this process opened and has not closed (weakly held).
_OPEN_POOLS: weakref.WeakSet[Any] = weakref.WeakSet()
_open_pools_lock = threading.Lock()
_exit_closer_registered = False
#: How long one pool may take to close at exit.
_EXIT_CLOSE_TIMEOUT_S = 2.0


def close_at_exit(pool: Any) -> None:
    """Close *pool* before the interpreter shuts down, if it is still open.

    psycopg_pool's ``__del__`` stops a pool's worker threads, and at
    interpreter shutdown Python 3.14 refuses to join a thread: every ``kazma``
    command that touched Postgres ended with "Exception ignored while calling
    deallocator ... ConnectionPool.__del__ ... PythonFinalizationError"
    (2026-11-19, ``kazma migrate import``). An ``atexit`` handler runs before
    that, and a closed pool's ``__del__`` does nothing. Every sync pool
    Kazma opens is registered here (gate:
    ``tests/test_pools_closed_at_exit.py``).
    """
    global _exit_closer_registered
    with _open_pools_lock:
        _OPEN_POOLS.add(pool)
        if not _exit_closer_registered:
            atexit.register(_close_open_pools)
            _exit_closer_registered = True


def _close_open_pools() -> None:
    with _open_pools_lock:
        pools = list(_OPEN_POOLS)
        _OPEN_POOLS.clear()
    errors: tuple[type[BaseException], ...] = (OSError, RuntimeError)
    try:
        import psycopg

        errors = (psycopg.Error, *errors)
    except ImportError:
        pass
    for pool in pools:
        # Exiting: one pool's failure stops no other.
        try:
            pool.close(timeout=_EXIT_CLOSE_TIMEOUT_S)
        except errors as exc:
            logger.debug("[PostgresPool] close at exit failed: %s", type(exc).__name__)


def _dsn_sets(dsn: str, param: str) -> bool:
    """Whether the operator's DSN names *param* (URL or key=value form)."""
    try:
        from psycopg import Error as PsycopgError
        from psycopg.conninfo import conninfo_to_dict
    except ImportError:
        return param in (dsn or "")
    try:
        return param in conninfo_to_dict(dsn)
    except PsycopgError:  # an odd DSN is the pool's to reject
        return param in (dsn or "")


def pool_connection_kwargs(dsn: str, **base: Any) -> dict[str, Any]:
    """Connection keywords for every psycopg pool Kazma opens.

    *base* plus a connect timeout (unless the DSN sets one). psycopg waits up
    to 130 s for a connection that does not answer, and Docker Desktop's port
    proxy accepts the TCP connection while the database container is down:
    after the Docker engine restarted on 2026-09-28 the pools' reconnects
    hung, and they stayed empty for a minute after Postgres was back. Used by
    the shared pool here and the checkpointer's (``checkpoints_pg``).
    """
    kwargs = dict(base)
    if not _dsn_sets(dsn, "connect_timeout"):
        kwargs["connect_timeout"] = _CONNECT_TIMEOUT_S
    return kwargs


def _without_nul(params: tuple | list | dict) -> tuple | list | dict:
    """String parameters with U+0000 replaced by U+FFFD (Postgres rejects NUL)."""
    def clean(v: object) -> object:
        return v.replace("\x00", "�") if isinstance(v, str) and "\x00" in v else v

    if isinstance(params, dict):
        return {k: clean(v) for k, v in params.items()}
    return type(params)(clean(v) for v in params)


class PostgresPool:
    """Thin wrapper around psycopg ConnectionPool (sync, shared)."""

    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 10) -> None:
        psycopg, dict_row = require_postgres_driver()
        try:
            from psycopg_pool import ConnectionPool  # type: ignore
        except ImportError as exc:
            raise ImportError(
                "Postgres pool requires: pip install 'psycopg[binary,pool]>=3.1'"
            ) from exc

        self._dict_row = dict_row
        # What a lost server raises here: told to the availability state
        # (db.availability), never caught.
        self._driver_errors: tuple[type[BaseException], ...] = (psycopg.Error,)
        # timeout = seconds a caller waits for a free connection. Default 30
        # let /health/ready pin the event loop while pool workers sat in
        # wait_conn (live 2026-08-31). Fail the ping instead of hanging.
        try:
            checkout_s = float(os_env("KAZMA_PG_POOL_TIMEOUT", "5"))
        except ValueError:
            checkout_s = 5.0
        checkout_s = max(1.0, min(checkout_s, 30.0))
        self._dsn = dsn
        self._max_size = max_size
        self._checkout_s = checkout_s
        # The space half (Spaces S4-01 step 3): opened on the first space
        # checkout once the second lock is armed; never while it is not.
        self._space_pool: Any = None
        self._space_lock = threading.Lock()
        # When a failed space checkout was last judged, and the verdict:
        # (when, the owner cannot sign in either, why the space role cannot).
        self._space_verdict: tuple[float, bool, str | None] | None = None
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=checkout_s,
            kwargs=pool_connection_kwargs(dsn, row_factory=dict_row, autocommit=False),
            # A connection the server closed (a restart, an idle kill) is
            # replaced at checkout, not handed to a caller as an error: on
            # 2026-09-28 the document worker's claims failed with "the
            # connection is closed" after the database came back.
            check=ConnectionPool.check_connection,
            open=True,
        )
        close_at_exit(self._pool)
        logger.info(
            "[PostgresPool] opened min=%s max=%s timeout=%s",
            min_size,
            max_size,
            checkout_s,
        )

    @contextmanager
    def connection(self, *, timeout: float | None = None) -> Generator[Any, None, None]:
        # The pool's answers feed the one availability state: a lost server
        # marks the database away (once, for every caller), an answer after
        # that marks it back. Never refused here: psycopg's own timeout
        # bounds a checkout while the database is away.
        # Which door the statements go through, counted (Spaces S4-01 step
        # 1, report mode): nothing is sent and nothing is refused.
        space_doors.checkout("shared")
        if row_security.armed():
            # The second lock (S4-01): whose statements these are decides the
            # pool -- a space's, the install's, or none (refused, unsent).
            space = row_security.checkout_space()
            if space:
                with self._space_checkout(space, timeout) as conn:
                    yield conn
                return
        start = _availability.now()
        try:
            with self._pool.connection(timeout=timeout) as conn:
                yield conn
        except self._driver_errors as exc:
            _availability.note_failure("pool", exc)
            raise
        _availability.note_success("pool", since=start)

    def held_connection(self) -> Any:
        """A checkout of this pool's door, held open until its ``close()``:
        for the stores that open and close a connection themselves (the
        memory mirror, pgvector) on Kazma's own database once the second lock
        is armed, so their statements take the door of their space, the
        install's, or none (S4-01 step 3). Its rows are tuples while held, as
        those stores' own connections give them."""
        return _HeldConnection(self.connection())

    def _space_half(self) -> Any:
        """The pool that signs in as the space role (the address's own
        options kept, the role last: ``row_security.space_conninfo``), as
        large as the install's (review M2). Closed, it makes no half of its
        own: a space's write to a closed pool fails as the install's does
        (S4-01 step 5; the checkpointer's pool, step 4 review L3) -- asked
        again under the lock ``close()`` takes too, as a close may come
        between the first look and the lock (step 4 delta review N2)."""
        from psycopg_pool import PoolClosed  # type: ignore

        if self._pool.closed:
            raise PoolClosed("the shared pool is closed")
        with self._space_lock:
            if self._pool.closed:
                raise PoolClosed("the shared pool is closed")
            if self._space_pool is None:
                from psycopg_pool import ConnectionPool  # type: ignore

                self._space_pool = ConnectionPool(
                    conninfo=row_security.space_conninfo(self._dsn),
                    min_size=0,
                    max_size=self._max_size,
                    timeout=self._checkout_s,
                    kwargs=pool_connection_kwargs(self._dsn, row_factory=self._dict_row, autocommit=False),
                    connection_class=row_security.space_connection_class(),
                    configure=row_security.check_space_role,
                    reset=row_security.end_space,
                    check=ConnectionPool.check_connection,
                    open=True,
                )
                close_at_exit(self._space_pool)
            return self._space_pool

    @contextmanager
    def _space_checkout(self, space: str, timeout: float | None) -> Generator[Any, None, None]:
        # Before the try: a closed pool raises PoolClosed as the install's
        # checkout does, and is no failure of the space half's to say.
        half = self._space_half()
        start = _availability.now()
        try:
            with half.connection(timeout=timeout) as conn:
                row_security.begin_space(conn, space)
                with row_security.holding(space):
                    yield conn
        except self._driver_errors as exc:
            self._space_failed(exc)
            # A right refused: a restore may have taken the space role's
            # rights (S4-01 step 6); looked at once, off this path.
            second_lock.space_right_refused(exc)
            raise
        _availability.note_success("pool", since=start)

    def _space_failed(self, exc: BaseException) -> None:
        """A space checkout failed. An outage when the owner cannot sign in
        either (§44); else the space half's own problem, said in words that
        tell a refused sign-in from a full pool (review M1, step 3 review
        L3). The verdict -- one direct sign-in each -- holds for a minute, so
        failing checkouts do not each sign in twice."""
        if not _availability.is_outage(exc):
            return
        now = time.monotonic()
        verdict = self._space_verdict
        if verdict is None or now - verdict[0] >= 60.0:
            owner_refused = refusal_reason(self._dsn) is not None
            space_refused = None if owner_refused else refusal_reason(row_security.space_conninfo(self._dsn))
            verdict = self._space_verdict = (now, owner_refused, space_refused)
        if verdict[1]:
            _availability.note_failure("pool", exc)
            return
        row_security.say_space_half_failed(verdict[2], type(exc).__name__)

    def execute(self, sql: str, params: tuple | list | dict | None = None) -> list[dict]:
        """Run *sql* and commit; return its rows.

        Only a statement that produces rows returns any: an ``UPDATE`` or
        ``DELETE`` without ``RETURNING`` gives ``[]`` however many rows it
        touched. To count what a write changed, add ``RETURNING`` and count
        the rows (``TaskStore.prune_tasks`` reported 0 until it did).
        """
        # Postgres text cannot hold NUL: one raw U+0000 in any string
        # parameter fails the whole statement. JSON parameters are cleaned
        # where they are encoded (pg_helpers.json_dumps).
        if params is not None:
            params = _without_nul(params)
        with self.connection() as conn:
            with conn.cursor() as cur:
                if params is None:
                    cur.execute(sql)
                else:
                    cur.execute(sql, params)
                if cur.description:
                    rows = list(cur.fetchall())
                else:
                    rows = []
            conn.commit()
            return rows

    def execute_one(self, sql: str, params: tuple | list | dict | None = None) -> dict | None:
        rows = self.execute(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        # Under the half's lock: no half is made while the pool closes, and
        # one made just before is closed with it (step 4 delta review N2).
        with self._space_lock:
            for pool in (self._pool, self._space_pool):
                if pool is None:
                    continue
                try:
                    pool.close()
                except (*self._driver_errors, OSError, RuntimeError) as exc:
                    logger.debug("[PostgresPool] close failed: %s", type(exc).__name__)


class _HeldConnection:
    """:meth:`PostgresPool.connection` entered now and left at ``close()``.

    A transaction left open -- failed, or never committed by the store --
    is rolled back first, as the stores' own connections do (step 3 review
    L2: an INSERT before a Python error was committed); the door's block
    then gives the connection back. Closed where it was opened (the door's
    context is this thread's)."""

    def __init__(self, door: Any) -> None:
        from psycopg.rows import tuple_row

        self._checkout = door
        self._conn = door.__enter__()
        self._rows = self._conn.row_factory
        self._conn.row_factory = tuple_row

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def close(self) -> None:
        checkout, self._checkout = self._checkout, None
        if checkout is None:
            return
        import psycopg
        from psycopg.pq import TransactionStatus

        try:
            if not self._conn.closed and self._conn.info.transaction_status in (
                    TransactionStatus.INERROR, TransactionStatus.INTRANS):
                self._conn.rollback()
        except (psycopg.Error, OSError) as exc:  # the door's block below discards a broken connection
            logger.debug("[PostgresPool] rollback before giving back a held connection failed: %s",
                         type(exc).__name__)
        self._conn.row_factory = self._rows
        checkout.__exit__(None, None, None)


class PostgresUnreachable(RuntimeError):
    """The shared pool could not open. ``reason`` is Postgres's own answer, in
    words (``refusal_reason``), when one could be read."""

    def __init__(self, attempts: int, reason: str | None, *, away: bool = False) -> None:
        self.reason = reason
        self.away = away
        if away:
            # Refused without trying: the database is known to be away
            # (db.availability), and its prober says when it is back.
            text = "Postgres is not answering"
        else:
            text = f"Postgres pool unreachable after {attempts} attempts"
        super().__init__(f"{text}: {reason}" if reason else text)


class PostgresDriverMissing(RuntimeError):
    """Kazma has a Postgres address and no driver to reach it with.

    Not an outage: the server may be fine, and waiting does not install a
    package. On the drill VM (2026-11-06) ``kazma setup postgres`` wrote
    ``KAZMA_DATABASE_URL`` into an environment without psycopg; the boot
    waited, every surface said the database was unreachable, and the cause
    was only ``(ImportError)`` in kazma.log. ``reason`` says what to run."""

    driver_missing = True

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self.away = False
        super().__init__(reason)


#: The reason, in words, wherever it is shown (the boot wait, the guard, the log).
DRIVER_MISSING = ("Kazma's Postgres driver is not installed in this Python environment "
                  "(the kazma[postgres] extra: psycopg, psycopg_pool): run kazma setup postgres, "
                  "which installs it")


#: What the pool imports to reach Postgres.
DRIVER_MODULES = ("psycopg", "psycopg.rows", "psycopg_pool")


def _import_all(modules: tuple[str, ...]) -> None:
    import importlib

    for name in modules:
        importlib.import_module(name)


def driver_missing(modules: tuple[str, ...] = DRIVER_MODULES) -> str | None:
    """Why this environment cannot reach Postgres at all, or None.

    A boot waiting for its database finds a driver installed meanwhile: the
    import system's directory caches are cleared before a module is called
    missing, so the next try of the wait goes on with no restart."""
    try:
        _import_all(modules)
    except ImportError:
        import importlib

        importlib.invalidate_caches()
        try:
            _import_all(modules)
        except ImportError as exc:
            return f"{DRIVER_MISSING} (missing: {exc.name or exc})"
    return None


_ROLE_RE = re.compile(r'role "([^"]+)" does not exist')
_DATABASE_RE = re.compile(r'database "([^"]+)" does not exist')
_PASSWORD_RE = re.compile(r'password authentication failed for user "([^"]+)"')


def _word_refusal(message: str, *, host: str = "", port: int | None = None) -> str:
    """Postgres's answer to a sign-in, said so the owner knows what to fix."""
    text = " ".join(str(message or "").split())
    where = f"{host}:{port}" if host and port else (host or "the database address")
    found = _PASSWORD_RE.search(text)
    if found:
        return (f"Postgres refused the password for {found.group(1)}: the password in "
                f"KAZMA_DATABASE_URL is not the role's, or the role has none")
    found = _ROLE_RE.search(text)
    if found:
        return f"Postgres has no role named {found.group(1)}"
    found = _DATABASE_RE.search(text)
    if found:
        return f"Postgres has no database named {found.group(1)}"
    lowered = text.lower()
    if "no pg_hba.conf entry" in lowered:
        return "Postgres's pg_hba.conf does not let this sign-in in"
    if "starting up" in lowered:
        return "Postgres is still starting"
    if "too many clients" in lowered or "too many connections" in lowered:
        return "Postgres has no free connection (too many clients)"
    if any(word in lowered for word in ("connection refused", "actively refused", "timeout expired",
                                        "could not connect", "is the server running",
                                        "could not translate host")):
        return f"nothing answered at {where}: is the database running?"
    from kazma_core.security.url_credentials import mask_urls_in_text

    return mask_urls_in_text(text)[:240] or "Postgres gave no reason"


def refusal_reason(dsn: str, *, timeout_s: int = 5) -> str | None:
    """Why Postgres will not let Kazma in at *dsn*, or None when it does.

    The pool reports only ``PoolTimeout``; Postgres's own answer went to
    stderr, and the log said "unreachable" for 18 minutes while Postgres was
    refusing a role with no password (live 2026-11-03). One direct sign-in,
    after the pool has given up, reads the answer.
    """
    from urllib.parse import urlsplit

    missing = driver_missing()
    if missing:
        return missing  # no sign-in can be tried: that IS the reason
    try:
        psycopg, _dict_row = require_postgres_driver()
    except ImportError:
        return DRIVER_MISSING
    try:
        parts = urlsplit(dsn)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, port = "", None
    try:
        conn = psycopg.connect(dsn, connect_timeout=timeout_s, autocommit=True)
    except (psycopg.Error, OSError) as exc:
        return _word_refusal(str(exc), host=host, port=port)
    conn.close()
    return None


def shared_pool_max() -> int:
    """How many connections the shared pool may hold (``KAZMA_PG_POOL_MAX``,
    10); armed, its space half as many again (``db.second_lock``'s budget
    reads the same number)."""
    return int(os_env("KAZMA_PG_POOL_MAX", "10"))


def get_postgres_pool() -> PostgresPool | None:
    """Return shared pool when Postgres is configured; else None.

    Retries pool creation on transient connection failures — psycopg's
    ``ConnectionPool(open=True)`` can fail its first ``check()`` on a brief
    network blip (common on Windows against a Docker-bridge, or when the DB
    container just started). A transient failure here previously surfaced as
    ``RuntimeError("Postgres pool unavailable")`` in ``reconcile_from_yaml``
    and crashed boot. We now retry a few times with a short backoff so a
    momentary unreachable DB doesn't kill startup.

    Note: we check the DSN directly rather than ``is_postgres()`` so that a
    caller that already determined Postgres is active (``_use_postgres()``)
    isn't tripped up by an env-var resolution race between that check and
    this call (the .env load can settle at slightly different moments during
    early boot). If a DSN is present, we honor it.
    """
    global _pool
    dsn = get_database_url()
    if not dsn and not is_postgres():
        return None
    with _lock:
        if _pool is None:
            if _availability.is_away():
                # Live 2026-11-03/04: every caller rebuilt the pool for itself
                # through an eleven-hour outage -- 3,080 "attempt failed"
                # lines and 6,192 of the pool's own. The prober signs in every
                # 15 s; until it gets in, nobody waits on a pool that cannot
                # open.
                raise PostgresUnreachable(0, _availability.cached_reason(), away=True)
            if not dsn:
                dsn = get_database_url()
            if not dsn:
                return None
            # Normalize postgres:// → postgresql:// for psycopg
            if dsn.startswith("postgres://"):
                dsn = "postgresql://" + dsn[len("postgres://") :]
            missing = driver_missing()
            if missing:
                # Five attempts and a sign-in cannot install a package: said
                # once at ERROR, then raised at once (the boot wait passes the
                # reason to the guard and the log).
                global _driver_missing_said
                if not _driver_missing_said:
                    logger.error("[PostgresPool] %s", missing)
                    _driver_missing_said = True
                raise PostgresDriverMissing(missing)
            min_size = int(os_env("KAZMA_PG_POOL_MIN", "1"))
            max_size = shared_pool_max()

            import time

            attempts = max(1, min(int(os_env("KAZMA_PG_POOL_RETRIES", "5")), 5))
            delay = max(0.0, min(float(os_env("KAZMA_PG_POOL_RETRY_DELAY", "1.0")), 5.0))
            last_exc: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    _pool = PostgresPool(dsn, min_size=min_size, max_size=max_size)
                    _ensure_core_schema(_pool)
                    break
                except Exception as exc:
                    # Pool construction/health-check failed. Reset any
                    # half-built pool and retry — the DB may be mid-startup.
                    last_exc = exc
                    logger.debug(
                        "[PostgresPool] attempt %d/%d failed (%s)",
                        attempt,
                        attempts,
                        type(exc).__name__,
                    )
                    if _pool is not None:
                        _pool.close()
                    _pool = None
                    if attempt < attempts:
                        time.sleep(delay)
            if _pool is None:
                # All retries exhausted — surface the underlying cause so
                # callers see WHY (not just "pool unavailable"): Postgres's
                # own answer to one direct sign-in.
                reason = refusal_reason(dsn)
                # An outage is said once, by the availability state (one
                # WARNING when its prober confirms it, one INFO when it is
                # back). Anything else -- a schema lock, a permission -- is
                # this pool's own failure, said here.
                if not _availability.note_failure("pool", last_exc, reason=reason):
                    logger.error(
                        "[PostgresPool] could not open after %d attempts (%s)",
                        attempts, type(last_exc).__name__,
                    )
                raise PostgresUnreachable(attempts, reason) from last_exc
        return _pool


def reset_postgres_pool() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def os_env(key: str, default: str) -> str:
    import os

    return (os.environ.get(key) or default).strip() or default


@install_statements("the shared tables are made once, for every space")
def _ensure_core_schema(pool: PostgresPool) -> None:
    """Idempotent schema for multi-replica shared tables."""
    from kazma_core.db.pg_schema import ensure_schema, split_statements

    ddl = """
    CREATE TABLE IF NOT EXISTS kazma_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        category TEXT DEFAULT 'general',
        updated_at TIMESTAMPTZ DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS kazma_web_sessions (
        session_hash TEXT PRIMARY KEY,
        payload JSONB NOT NULL,
        expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS kazma_platform_users (
        user_id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'operator',
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        meta JSONB DEFAULT '{}'::jsonb
    );
    CREATE TABLE IF NOT EXISTS kazma_chat_sessions (
        tenant_id TEXT NOT NULL DEFAULT 'default',
        session_id TEXT NOT NULL,
        messages JSONB NOT NULL DEFAULT '[]'::jsonb,
        created_at TEXT DEFAULT '',
        updated_at TEXT DEFAULT '',
        total_cost DOUBLE PRECISION DEFAULT 0,
        total_tokens INTEGER DEFAULT 0,
        thread_id TEXT DEFAULT '',
        title TEXT DEFAULT '',
        archived BOOLEAN DEFAULT FALSE,
        pinned BOOLEAN DEFAULT FALSE,
        PRIMARY KEY (tenant_id, session_id)
    );
    CREATE TABLE IF NOT EXISTS kazma_swarm_tasks (
        id TEXT PRIMARY KEY,
        type TEXT NOT NULL,
        prompt TEXT NOT NULL,
        status TEXT NOT NULL,
        workers JSONB DEFAULT '[]'::jsonb,
        result JSONB,
        context TEXT DEFAULT '',
        metadata JSONB DEFAULT '{}'::jsonb,
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        cost DOUBLE PRECISION DEFAULT 0,
        tokens INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_web_sessions_exp ON kazma_web_sessions(expires_at);
    CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON kazma_chat_sessions(updated_at);
    CREATE INDEX IF NOT EXISTS idx_swarm_tasks_status ON kazma_swarm_tasks(status);
    """
    with pool.connection(timeout=5.0) as conn:
        with conn.cursor() as cur:
            # Boot schema locks must not turn a bounded connection retry
            # into an unlimited wait. Scoped to this transaction only.
            cur.execute("SET LOCAL statement_timeout = '5s'")
            # Column migrations for pre-existing databases (CREATE TABLE IF
            # NOT EXISTS only helps fresh installs) are sent only when the
            # column is missing (db.pg_schema: an ALTER takes an exclusive
            # lock before it looks, and waited out every pg_dump). An error
            # here is real -- it aborts this transaction, the tables above
            # included -- so it goes to the caller's retry loop, never
            # swallowed.
            ensure_schema(cur, [
                *split_statements(ddl),
                "ALTER TABLE kazma_chat_sessions ADD COLUMN IF NOT EXISTS pinned BOOLEAN DEFAULT FALSE",
            ])
        conn.commit()
    logger.info("[PostgresPool] core schema ensured")
