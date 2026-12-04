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
* pgvector's table: pgvector is not a trusted extension, so only a
  superuser makes it in a database, and Kazma's login is not one. When the
  real database has pgvector's table and the login is no superuser, the
  scratch database is made from :data:`VECTOR_TEMPLATE` (a superuser makes
  it once, from ``template0`` with pgvector alone:
  ``deploy/postgres/kazma_vector_template.sql``), and what it was given is
  read before any maker runs: anything but pgvector's own objects
  (:func:`template_strangers`) is refused. With no template the reference
  says the script. Until 2026-12-04 the scratch database came from
  ``template0`` alone, and every pgvector install's look read "could not be
  made" (CI's pgvector jobs, red from 286fb8a0f).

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

__all__ = ["MAKERS", "OUTSIDE_THE_RULES", "VECTOR_TEMPLATE", "VectorExtensionRefused", "VectorTemplateRefused", "make",
           "scratch_database", "template_strangers"]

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


#: The template a superuser makes once on a server whose Kazma uses
#: pgvector: ``template0`` and pgvector's extension, nothing else
#: (``deploy/postgres/kazma_vector_template.sql``, a template no one may
#: connect to). Kazma only reads it and makes its scratch database from it.
VECTOR_TEMPLATE = "kazma_vector_template"
VECTOR_TEMPLATE_SCRIPT = "deploy/postgres/kazma_vector_template.sql"

#: The catalogs a template's objects are read from: every object made after
#: ``initdb`` (an OID from 16384 on) is pgvector's own, or one Postgres made
#: for one of them (an array type, an operator family's members), or it is
#: a stranger (:func:`template_strangers`).
_TEMPLATE_CATALOGS = (
    "pg_namespace", "pg_class", "pg_proc", "pg_type", "pg_operator", "pg_opclass", "pg_opfamily", "pg_amop",
    "pg_amproc", "pg_am", "pg_cast", "pg_collation", "pg_conversion", "pg_language", "pg_trigger",
    "pg_event_trigger", "pg_policy", "pg_rewrite", "pg_attrdef", "pg_constraint", "pg_ts_config", "pg_ts_dict",
    "pg_ts_parser", "pg_ts_template", "pg_foreign_data_wrapper", "pg_foreign_server", "pg_publication",
    "pg_statistic_ext", "pg_default_acl", "pg_transform",
)
#: The extensions the template may hold: ``template0``'s own and pgvector.
_TEMPLATE_EXTENSIONS = ("plpgsql", "vector")


class _ScratchNameError(RuntimeError):
    """A name that is not a scratch database's, or the address's own
    database: never created or dropped."""


class VectorTemplateRefused(RuntimeError):
    """A copy of :data:`VECTOR_TEMPLATE` holds what is not ``template0``'s
    or pgvector's (*strangers*, :func:`template_strangers`): never used."""

    def __init__(self, strangers: list[str]) -> None:
        self.strangers = strangers
        super().__init__(f"{VECTOR_TEMPLATE} holds what is not pgvector's: {'; '.join(strangers[:12])}")


class VectorExtensionRefused(RuntimeError):
    """pgvector's table is compared, and the scratch database cannot hold
    pgvector: Kazma's login may not make it (no superuser) and the server
    has no :data:`VECTOR_TEMPLATE`."""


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


def _template_for(conn: Any, vectors: bool) -> str:
    """The template the scratch database is made from: ``template0``, or
    :data:`VECTOR_TEMPLATE` when pgvector's table is compared, Kazma's login
    is no superuser and the server has the template (a template no one but
    a superuser may change)."""
    if not vectors:
        return "template0"
    superuser = conn.execute("SELECT r.rolsuper FROM pg_catalog.pg_roles r "
                             "WHERE r.rolname OPERATOR(pg_catalog.=) CURRENT_USER").fetchone()
    if superuser and superuser[0]:
        return "template0"
    template = conn.execute("SELECT d.datistemplate FROM pg_catalog.pg_database d "
                            "WHERE d.datname OPERATOR(pg_catalog.=) %s::pg_catalog.name", (VECTOR_TEMPLATE,)).fetchone()
    return VECTOR_TEMPLATE if template and template[0] else "template0"


def template_strangers(conn: Any) -> list[str]:
    """What a database made from :data:`VECTOR_TEMPLATE` holds that is not
    ``template0``'s or pgvector's: every object made after ``initdb`` that
    is no extension's member nor made by Postgres for one (an array type,
    an operator family's entries), every extension but plpgsql and vector,
    and a vector a superuser does not own or that is not in ``public``.
    Empty: the template is ``template0`` and pgvector. *conn* is on that
    database, its catalog path pinned."""
    objects = " UNION ALL ".join(
        f"SELECT 'pg_catalog.{catalog}'::pg_catalog.regclass AS cls, t.oid AS id FROM pg_catalog.{catalog} t "
        f"WHERE t.oid OPERATOR(pg_catalog.>=) 16384::pg_catalog.oid" for catalog in _TEMPLATE_CATALOGS)
    rows = conn.execute(
        "WITH members AS (SELECT d.classid, d.objid FROM pg_catalog.pg_depend d WHERE d.refclassid "
        "OPERATOR(pg_catalog.=) 'pg_catalog.pg_extension'::pg_catalog.regclass AND d.deptype OPERATOR(pg_catalog.=) "
        f"'e'), objects AS ({objects}) "
        "SELECT o.object_kind, o.identity FROM (SELECT x.cls, x.id, "
        "(pg_catalog.pg_identify_object(x.cls, x.id, 0)).type AS object_kind, "
        "(pg_catalog.pg_identify_object(x.cls, x.id, 0)).identity AS identity FROM objects x) o "
        "WHERE NOT EXISTS (SELECT 1 FROM members m WHERE m.classid OPERATOR(pg_catalog.=) o.cls "
        "AND m.objid OPERATOR(pg_catalog.=) o.id) AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d "
        "JOIN members m ON m.classid OPERATOR(pg_catalog.=) d.refclassid AND m.objid OPERATOR(pg_catalog.=) "
        "d.refobjid WHERE d.classid OPERATOR(pg_catalog.=) o.cls AND d.objid OPERATOR(pg_catalog.=) o.id "
        "AND d.deptype OPERATOR(pg_catalog.=) ANY ('{i,a}'::pg_catalog.\"char\"[])) ORDER BY 1, 2").fetchall()
    out = [f"{kind} {identity}" for kind, identity in rows]
    for name, owner_super, schema in conn.execute(
            "SELECT e.extname::pg_catalog.text, r.rolsuper, n.nspname::pg_catalog.text FROM pg_catalog.pg_extension e "
            "JOIN pg_catalog.pg_roles r ON r.oid OPERATOR(pg_catalog.=) e.extowner JOIN pg_catalog.pg_namespace n "
            "ON n.oid OPERATOR(pg_catalog.=) e.extnamespace ORDER BY 1").fetchall():
        if name not in _TEMPLATE_EXTENSIONS:
            out.append(f"extension {name}")
        elif name == "vector" and not (owner_super and schema == "public"):
            out.append("extension vector: not a superuser's, or not in public")
    return out


def _check_template(url: str, name: str) -> None:
    """Refuse a scratch database made from :data:`VECTOR_TEMPLATE` that
    holds anything but ``template0`` and pgvector (:func:`template_strangers`)."""
    import psycopg
    from psycopg.conninfo import make_conninfo

    from kazma_core.db.row_security import _owner_conninfo

    with psycopg.connect(_owner_conninfo(make_conninfo(url, dbname=name)), autocommit=True,
                         connect_timeout=10) as conn:
        strangers = template_strangers(conn)
    if strangers:
        raise VectorTemplateRefused(strangers)


@contextmanager
def scratch_database(url: str, *, vectors: bool = False) -> Iterator[str]:
    """A database of its own on the server of *url*, made from
    ``template0`` as Kazma's login (from :data:`VECTOR_TEMPLATE` when
    *vectors* asks for pgvector and the login may not make it,
    :func:`_template_for`; what it was given read first), and its address
    with the search path pinned (:data:`MAKERS_PATH`, after the address's
    own options); dropped after the block (``WITH (FORCE)``), whatever
    happened. Raises what the driver raises."""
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
        template = _template_for(conn, vectors)
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.SQL("template0") if template == "template0" else sql.Identifier(template)))
    try:
        if template == VECTOR_TEMPLATE:
            _check_template(url, name)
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
    """pgvector's table as memory makes it. A login that may not make the
    extension in a database with none raises :class:`VectorExtensionRefused`."""
    from psycopg import errors

    from kazma_core.memory.backends import PgvectorBackend

    try:
        PgvectorBackend(dsn=dsn, collection=table, dimension=int(dimension or 1024))._ensure_table()
    except errors.InsufficientPrivilege as exc:
        raise VectorExtensionRefused(
            f"Kazma's login may not make pgvector's extension (only a superuser does), and the server has no "
            f"{VECTOR_TEMPLATE} to make the reference from") from exc
