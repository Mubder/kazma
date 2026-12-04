"""Kazma's own Postgres schema, made beside the real one: the second lock's reference (Spaces S4-01 step 6).

The second lock's look compares every rule's table with what Kazma itself
makes, by structure: its columns (types, collations, NOT NULL, identity,
generated), its defaults, constraints, indexes, triggers and policies with
every catalog edge their expressions have, and every function, operator and
collation those edges reach (``row_security._shape``). What Kazma makes is
not written down by hand: it is made, by the same code the stores run
(:data:`MAKERS`), in a database of its own on the same server, the rules put
in place there by ``row_security.apply``, read, and dropped.

* :func:`scratch_database` -- ``CREATE DATABASE ... TEMPLATE template0`` as
  Kazma's login (the role file gives it CREATEDB), dropped after, whatever
  happened; one a stopped process left (named with its time) is dropped by
  the next once a day old, and nothing else is.
* :func:`make` -- every maker on the scratch database's address, inside the
  install's door (the scratch database is no space's).

Every call site of ``pg_schema.ensure_schema`` in the product is a maker
here, or declared as making no rule's table (:data:`OUTSIDE_THE_RULES`):
``tests/test_reference_schema.py`` holds both lists to the source.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["MAKERS", "OUTSIDE_THE_RULES", "make", "scratch_database"]

#: Every module that makes or changes a rule's table on Postgres, and what
#: it makes. :func:`make` runs each, as the store does.
MAKERS: dict[str, str] = {
    "kazma_core.db.postgres_pool": "the core tables: settings, chats, swarm tasks, users, web sessions",
    "kazma_core.swarm.task_store": "the swarm's task columns and its worker metrics",
    "kazma_core.documents.jobs_pg": "document jobs and their events",
    "kazma_core.documents.repository_pg": "documents, versions, blobs, artifacts, the ACL, tombstones, chunks",
    "kazma_core.documents.admission": "the intake's reservations and its mutex",
    "kazma_core.documents.audit": "the audit events' guard function and trigger",
    "kazma_core.memory.state_backend": "the memory mirror's episodes and beliefs",
    "kazma_core.memory.backends": "pgvector's table, when memory's vectors are on pgvector",
    "kazma_core.checkpoints_pg": "LangGraph's checkpoint tables (its setup())",
    "kazma_core.db.row_security": "the rules: the checkpoints' space column, row security, the policies",
}

#: Every other module that makes tables in Kazma's database: none of them a
#: rule's (their tables are said by the rules' check as tables with no rule).
OUTSIDE_THE_RULES: dict[str, str] = {
    "kazma_core.agent.artifacts": "the agent's artifacts",
    "kazma_core.ide.file_checkpoints": "the IDE's file checkpoints",
    "kazma_core.safety.bus_bridge": "the approvals' bus",
    "kazma_gateway.adapters.callback_store": "the chat apps' callback records",
}

#: The largest pool a maker opens on the scratch database; one maker at a
#: time, so the reference fits in ``second_lock.HEADROOM``.
REFERENCE_POOL_MAX = 2

#: The scratch database's name: this, its time of making, a random part.
SCRATCH_PREFIX = "kazma_reference_"
_SCRATCH_NAME = re.compile(rf"^{SCRATCH_PREFIX}(\d{{10}})_[0-9a-f]{{12}}$")
#: A scratch database older than this was left by a stopped process.
LEFTOVER_AFTER_S = 86400


class _ScratchNameError(RuntimeError):
    """A name that is not a scratch database's, or the address's own
    database: never created or dropped."""


def _scratch_name(now: float) -> str:
    return f"{SCRATCH_PREFIX}{int(now):010d}_{secrets.token_hex(6)}"


def _assert_scratch(name: str, own_database: str) -> None:
    """Every CREATE and DROP passes here first: *name* is a scratch
    database's, and not *own_database* (the address's own, :func:`_named_database`)."""
    if not _SCRATCH_NAME.match(name):
        raise _ScratchNameError(f"refusing to touch {name!r}: not a reference database's name")
    if name == own_database:
        raise _ScratchNameError(f"refusing to touch {name!r}: it is the address's own database")


def _named_database(url: str) -> str:
    """The database the address *url* names ("" when it names none)."""
    from psycopg.conninfo import conninfo_to_dict

    return str(conninfo_to_dict(url).get("dbname") or "")


def _drop_leftovers(conn: Any, own_database: str, now: float) -> list[str]:
    """Drop the scratch databases Kazma's login owns that a stopped
    process left (older than :data:`LEFTOVER_AFTER_S`), and nothing else; a
    newer one may be another process's reference being made."""
    import psycopg
    from psycopg import sql

    rows = conn.execute("SELECT datname FROM pg_catalog.pg_database WHERE pg_catalog.pg_get_userbyid(datdba) "
                        "OPERATOR(pg_catalog.=) CURRENT_USER").fetchall()
    dropped: list[str] = []
    for (name,) in rows:
        found = _SCRATCH_NAME.match(str(name))
        if not found or int(found.group(1)) > now - LEFTOVER_AFTER_S:
            continue
        try:
            _assert_scratch(str(name), own_database)
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(str(name))))
            dropped.append(str(name))
        except (psycopg.Error, _ScratchNameError):
            logger.warning("[row_security] a leftover reference database %s could not be dropped", name,
                           exc_info=True)
    if dropped:
        logger.warning("[row_security] dropped %d leftover reference database(s) a stopped process left: %s",
                       len(dropped), ", ".join(dropped))
    return dropped


#: The path every maker's statement resolves names on in the scratch
#: database, whatever the login's own settings name: the path a space's
#: statements resolve on (``row_security.PINNED_OPTIONS``).
MAKERS_PATH = "public,pg_temp"


@contextmanager
def scratch_database(url: str) -> Iterator[str]:
    """A database of its own on the server of *url*, made from
    ``template0`` as Kazma's login, and its address with the search path
    pinned (:data:`MAKERS_PATH`, after the address's own options); dropped
    after the block (``WITH (FORCE)``), whatever happened. Raises what the
    driver raises."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    from kazma_core.db.row_security import _own_options, _owner_conninfo

    now = time.time()
    name = _scratch_name(now)
    own = _named_database(url)
    _assert_scratch(name, own)
    with psycopg.connect(_owner_conninfo(url), autocommit=True, connect_timeout=10) as conn:
        _drop_leftovers(conn, own, now)
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    try:
        yield make_conninfo(url, dbname=name,
                            options=f"{_own_options(url)} -c search_path={MAKERS_PATH}".strip())
    finally:
        try:
            with psycopg.connect(_owner_conninfo(url), autocommit=True, connect_timeout=10) as conn:
                conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        except psycopg.Error:
            logger.warning("[row_security] the reference's scratch database %s could not be dropped: drop it by "
                           "hand", name, exc_info=True)


def make(dsn: str, *, vector_table: str | None = None, vector_dimension: int | None = None) -> None:
    """Every maker of :data:`MAKERS` on *dsn*, as each store runs it, in the
    install's door. pgvector's table only for *vector_table*, of
    *vector_dimension*. Raises what a maker raises."""
    from kazma_core.spaces.row_work import install_statements

    with install_statements("the second lock's reference: Kazma's own schema in a scratch database"):
        _make_shared(dsn)
        _make_mirror(dsn)
        _make_checkpoints(dsn)
        if vector_table:
            _make_vectors(dsn, vector_table, vector_dimension)


def _make_shared(dsn: str) -> None:
    from kazma_core.db.pg_schema import ensure_schema
    from kazma_core.db.postgres_pool import PostgresPool, _ensure_core_schema
    from kazma_core.documents.admission import IntakeAdmissionStore
    from kazma_core.documents.audit import DocumentAuditStore
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.repository_pg import PostgresDocumentRepository
    from kazma_core.swarm.task_store import PG_SCHEMA as SWARM_SCHEMA

    pool = PostgresPool(dsn, min_size=1, max_size=REFERENCE_POOL_MAX)
    try:
        _ensure_core_schema(pool)
        with pool.connection() as conn:
            with conn.cursor() as cur:
                ensure_schema(cur, SWARM_SCHEMA)
            conn.commit()
        jobs = PostgresDocumentJobRepository(pool)
        repo = PostgresDocumentRepository(pool, tenant_quota_bytes=1)
        IntakeAdmissionStore(jobs)
        DocumentAuditStore(repo)
    finally:
        pool.close()


def _make_mirror(dsn: str) -> None:
    from kazma_core.memory.state_backend import PostgresStateBackend

    mirror = PostgresStateBackend(dsn)
    try:
        mirror._ensure()
    finally:
        mirror.close()


def _make_checkpoints(dsn: str) -> None:
    from kazma_core.checkpoints_pg import close_postgres_checkpointer, open_postgres_checkpointer

    async def _setup() -> None:
        saver = await open_postgres_checkpointer(dsn, max_size=REFERENCE_POOL_MAX)
        await close_postgres_checkpointer(saver)

    # psycopg's async connections need a selector loop on Windows; this runs
    # in a thread of its own (the look's, or a command's), never on the
    # server's loop.
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(_setup())


def _make_vectors(dsn: str, table: str, dimension: int | None) -> None:
    from kazma_core.memory.backends import PgvectorBackend

    PgvectorBackend(dsn=dsn, collection=table, dimension=int(dimension or 1024))._ensure_table()
