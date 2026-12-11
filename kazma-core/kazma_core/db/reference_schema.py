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
  Kazma's login (the role file gives it CREATEDB; a login without it is
  :class:`CreateDatabaseRefused`, said as that), dropped after, whatever
  happened. Its maker holds a lock named by it (a session advisory lock,
  on a connection with no idle timeout) from before it is made until it is
  dropped: one a stopped process left is no one's, and the next maker, or
  the next start that arms, drops it once no session uses it and it is
  :data:`UNHELD_MIN_AGE_S` old (:func:`drop_leftovers`; until 2026-12-04
  only once a day old). Nothing else is touched.
* :func:`make` -- every maker on the scratch database's address, inside the
  install's door (the scratch database is no space's).
* pgvector's table: pgvector is not a trusted extension, so only a
  superuser makes it in a database, and Kazma's login is not one. When the
  real database has pgvector's table and the login is no superuser, the
  scratch database is made from :data:`VECTOR_TEMPLATE` (a superuser makes
  it once, from ``template0`` with pgvector alone:
  ``deploy/postgres/kazma_vector_template.sql``). Only a template a
  superuser owns and no one may connect to is used (:func:`_template_for`;
  a login with CREATEDB alone could make one of that name first), and what
  a copy was given is read before any maker runs: anything but pgvector's
  own objects, or pgvector missing (:func:`_template_strangers`), is
  refused. With no template the reference says the script. Until
  2026-12-04 the scratch database came from ``template0`` alone, and every
  pgvector install's look read "could not be made" (CI's pgvector jobs,
  red from 286fb8a0f).

Every call site of ``pg_schema.ensure_schema`` in the product is a maker
here, or declared as making no rule's table (:data:`OUTSIDE_THE_RULES`):
``tests/test_reference_schema.py`` holds both lists to the source.
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["MAKERS", "OUTSIDE_THE_RULES", "VECTOR_TEMPLATE", "CreateDatabaseRefused", "VectorExtensionRefused",
           "VectorTemplateRefused", "drop_leftovers", "make", "scratch_database"]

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

#: Every statement on the reference's connections is bounded: the maker's
#: (CREATE and DROP DATABASE, the leftovers, the template's reading) and
#: every maker's and ``apply``'s on the scratch database. All of it is DDL
#: or a catalog read on an empty database, so one that runs this long is a
#: server that is stuck, and a start that arms waits for it (the review of
#: 1146b4148: connections, checkouts and ``apply``'s locks were bounded, a
#: statement was not, and LangGraph's setup is reached at start since).
#: Put before the address's own options (:func:`_bounded`): an install that
#: sets its own ``statement_timeout`` keeps it.
STATEMENT_TIMEOUT_MS = 120_000
_STATEMENT_BOUND = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"

#: The scratch database's name: this, its time of making, a random part.
SCRATCH_PREFIX = "kazma_reference_"
_SCRATCH_NAME = re.compile(rf"^{SCRATCH_PREFIX}(\d{{10}})_[0-9a-f]{{12}}$")

#: The maker's lock on its scratch database, a session advisory lock keyed
#: by the database's name, held on the connection that makes and drops it:
#: a process that stops lets it go with its connection. That connection
#: sits idle while the makers run, so it turns the server's idle-session
#: timeout off for itself (:data:`_NO_IDLE_TIMEOUT`, on servers that have
#: one): only its process stopping, or its connection broken, lets it go.
_MAKERS_LOCK = ("SELECT pg_catalog.pg_advisory_lock(pg_catalog.hashtextextended(%s::pg_catalog.text, "
                "0::pg_catalog.int8))")
#: ``idle_session_timeout`` (PostgreSQL 14 on, settable by any login for its
#: own session) off on the maker's connection; nothing on an older server.
_NO_IDLE_TIMEOUT = ("SELECT pg_catalog.set_config('idle_session_timeout', '0', false) "
                    "WHERE pg_catalog.current_setting('server_version_num')::pg_catalog.int4 "
                    "OPERATOR(pg_catalog.>=) 140000")
#: A scratch database no lock holds is still kept this long after it was
#: made (its name's time): an older Kazma takes no lock, and between its
#: CREATE DATABASE and its makers' first connection nothing shows it is in
#: use. It also bounds a maker whose connection broke while its makers ran
#: (the lock lost with it): its database is not dropped under it before
#: this, nor while a client is connected to it; a build that outlives both
#: may have it dropped, which fails that build as its finding (never "the
#: same"), made again at the next look.
UNHELD_MIN_AGE_S = 600
#: Kazma's login's scratch databases whose maker is gone: no session holds
#: the maker's lock (a bigint key is shown with its high half in classid,
#: its low half in objid, objsubid 1; on any database of the server) and no
#: session at all is connected to it (``pid``: a login that may not read
#: other roles' sessions still sees their pid). Their age is read from the
#: name (:data:`UNHELD_MIN_AGE_S`).
_LEFTOVERS_SQL = (
    "SELECT d.datname::pg_catalog.text FROM pg_catalog.pg_database d "
    "WHERE pg_catalog.pg_get_userbyid(d.datdba) OPERATOR(pg_catalog.=) CURRENT_USER "
    "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype OPERATOR(pg_catalog.=) 'advisory' "
    "AND l.granted AND l.objsubid OPERATOR(pg_catalog.=) 1 "
    "AND ((l.classid::pg_catalog.int8 OPERATOR(pg_catalog.<<) 32) OPERATOR(pg_catalog.|) l.objid::pg_catalog.int8) "
    "OPERATOR(pg_catalog.=) pg_catalog.hashtextextended(d.datname::pg_catalog.text, 0::pg_catalog.int8)) "
    "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_stat_activity a WHERE a.datid OPERATOR(pg_catalog.=) d.oid "
    "AND a.pid IS NOT NULL) ORDER BY 1")


#: The template a superuser makes once on a server whose Kazma uses
#: pgvector: ``template0`` and pgvector's extension, nothing else
#: (``deploy/postgres/kazma_vector_template.sql``, a template no one may
#: connect to). Kazma only reads it and makes its scratch database from it.
VECTOR_TEMPLATE = "kazma_vector_template"
VECTOR_TEMPLATE_SCRIPT = "deploy/postgres/kazma_vector_template.sql"

#: The catalogs a template's objects are read from: every object made after
#: ``initdb`` (an OID from 16384 on) is pgvector's own, or one Postgres made
#: for one of them (an array type, an operator family's members), or it is
#: a stranger (:func:`_template_strangers`).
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
    """:data:`VECTOR_TEMPLATE` is never used: a copy of it holds what is not
    ``template0``'s or pgvector's, or lacks pgvector (*strangers*,
    :func:`_template_strangers`); or it is not a template a superuser owns
    and no one may connect to (:func:`_template_for`). *what* says which."""

    #: What a copy holds that is not pgvector's (the default).
    HOLDS = "holds what is not pgvector's"
    #: The database of that name is not one a superuser made as the script does.
    NOT_A_SUPERUSERS = "is not a template a superuser owns and no one may connect to"

    def __init__(self, strangers: list[str], what: str = HOLDS) -> None:
        self.strangers = strangers
        self.what = what
        super().__init__(f"{VECTOR_TEMPLATE} {what}: {'; '.join(strangers[:12])}")


class VectorExtensionRefused(RuntimeError):
    """pgvector's table is compared, and the scratch database cannot hold
    pgvector: Kazma's login may not make it (no superuser) and the server
    has no :data:`VECTOR_TEMPLATE`."""


class CreateDatabaseRefused(RuntimeError):
    """Kazma's login may not create a database (no CREATEDB, and no
    superuser): the reference has nowhere to be made. The role file gives
    it (``deploy/postgres/kazma_app_role.sql``, run by ``kazma setup
    postgres``)."""


def _scratch_name(now: float) -> str:
    return f"{SCRATCH_PREFIX}{int(now):010d}_{secrets.token_hex(6)}"


def _assert_scratch(name: str, own_database: str) -> None:
    """Every CREATE and DROP passes here first: *name* is a scratch
    database's, and not *own_database* (the address's own, :func:`_named_database`)."""
    if not _SCRATCH_NAME.match(name):
        raise _ScratchNameError(f"refusing to touch {name!r}: not a reference database's name")
    if name == own_database:
        raise _ScratchNameError(f"refusing to touch {name!r}: it is the address's own database")


def _bounded(url: str, **params: Any) -> str:
    """*url* (with *params*, a ``dbname``) and its statements bounded:
    :data:`_STATEMENT_BOUND`, then the address's own options, which win."""
    from psycopg.conninfo import make_conninfo

    from kazma_core.db.row_security import _own_options

    return make_conninfo(url, **params, options=f"{_STATEMENT_BOUND} {_own_options(url)}".strip())


def _named_database(url: str) -> str:
    """The database the address *url* names ("" when it names none)."""
    from psycopg.conninfo import conninfo_to_dict

    return str(conninfo_to_dict(url).get("dbname") or "")


def _drop_leftovers(conn: Any, own_database: str, now: float | None = None) -> list[str]:
    """Drop the scratch databases Kazma's login owns that a stopped process
    left -- no session holds their maker's lock, none is connected to them
    (:data:`_LEFTOVERS_SQL`), and they were made more than
    :data:`UNHELD_MIN_AGE_S` ago (an older Kazma's, which takes no lock,
    may be between its CREATE and its first connection) -- and nothing
    else: one another process is making holds its lock. *conn* is Kazma's
    login's own, on any database of the server."""
    import psycopg
    from psycopg import sql

    at = time.time() if now is None else now
    dropped: list[str] = []
    for (name,) in conn.execute(_LEFTOVERS_SQL).fetchall():
        found = _SCRATCH_NAME.match(str(name))
        if not found or int(found.group(1)) > at - UNHELD_MIN_AGE_S:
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


def drop_leftovers(url: str) -> list[str]:
    """The scratch databases a stopped process left on the server of *url*,
    dropped now (:func:`_drop_leftovers`), as Kazma's login: a start that
    arms the lock asks first, so a crash's leftover lasts until the next
    start (and at least :data:`UNHELD_MIN_AGE_S`), not a day. Raises what
    the driver raises. Blocking."""
    from kazma_core.db.row_security import _owner_connect

    with _owner_connect(_bounded(url), autocommit=True) as conn:
        return _drop_leftovers(conn, _named_database(url))


#: The path every maker's statement resolves names on in the scratch
#: database, whatever the login's own settings name: the path a space's
#: statements resolve on (``row_security.PINNED_OPTIONS``).
MAKERS_PATH = "public,pg_temp"


def _login(conn: Any) -> tuple[bool, bool]:
    """Kazma's login as the catalog has it: (superuser, may create a database)."""
    row = conn.execute("SELECT r.rolsuper AS superuser, r.rolsuper OR r.rolcreatedb AS may_create "
                       "FROM pg_catalog.pg_roles r WHERE r.rolname OPERATOR(pg_catalog.=) CURRENT_USER").fetchone()
    return (bool(row[0]), bool(row[1])) if row else (False, False)


def _template_for(conn: Any, vectors: bool, superuser: bool) -> str:
    """The template the scratch database is made from: ``template0``, or
    :data:`VECTOR_TEMPLATE` when pgvector's table is compared, Kazma's login
    is no *superuser* and the server has the template. Only a template a
    superuser owns and no one may connect to is used: a login with CREATEDB
    alone may make a database of that name first (its pgvector refused), and
    Kazma said "no template" of it and held a second person back.
    A database of that name that is not such a template is
    :class:`VectorTemplateRefused`, saying what it is; with none, the
    extension's refusal says the script (:class:`VectorExtensionRefused`)."""
    if not vectors or superuser:
        return "template0"
    found = conn.execute(
        "SELECT d.datistemplate, d.datallowconn, r.rolsuper, pg_catalog.pg_get_userbyid(d.datdba)::pg_catalog.text "
        "AS owner FROM pg_catalog.pg_database d LEFT JOIN pg_catalog.pg_roles r ON r.oid OPERATOR(pg_catalog.=) "
        "d.datdba WHERE d.datname OPERATOR(pg_catalog.=) %s::pg_catalog.name", (VECTOR_TEMPLATE,)).fetchone()
    if not found:
        return "template0"
    is_template, allows_connections, owner_super, owner = found
    wrong = ([] if is_template else ["it is not a template"]) + (
        ["anyone may connect to it"] if allows_connections else []) + (
        [] if owner_super else [f"its owner {owner} is not a superuser"])
    if wrong:
        raise VectorTemplateRefused(wrong, VectorTemplateRefused.NOT_A_SUPERUSERS)
    return VECTOR_TEMPLATE


def _template_strangers(conn: Any) -> list[str]:
    """What a database made from :data:`VECTOR_TEMPLATE` holds that is not
    ``template0``'s or pgvector's: every object made after ``initdb`` that
    is no extension's member nor made by Postgres for one (an array type,
    an operator family's entries), every extension but plpgsql and vector,
    a vector a superuser does not own or that is not in ``public``, and no
    vector at all (a template whose pgvector was refused, as a login that
    is no superuser's is). Empty: the template is ``template0`` and
    pgvector. *conn* is on that database, its catalog path pinned."""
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
    extensions = conn.execute(
        "SELECT e.extname::pg_catalog.text, r.rolsuper, n.nspname::pg_catalog.text FROM pg_catalog.pg_extension e "
        "JOIN pg_catalog.pg_roles r ON r.oid OPERATOR(pg_catalog.=) e.extowner JOIN pg_catalog.pg_namespace n "
        "ON n.oid OPERATOR(pg_catalog.=) e.extnamespace ORDER BY 1").fetchall()
    for name, owner_super, schema in extensions:
        if name not in _TEMPLATE_EXTENSIONS:
            out.append(f"extension {name}")
        elif name == "vector" and not (owner_super and schema == "public"):
            out.append("extension vector: not a superuser's, or not in public")
    if "vector" not in {name for name, _owner, _schema in extensions}:
        out.append("extension vector: missing (the template is made with it)")
    return out


def _check_template(url: str, name: str) -> None:
    """Refuse a scratch database made from :data:`VECTOR_TEMPLATE` that
    holds anything but ``template0`` and pgvector (:func:`_template_strangers`)."""
    import psycopg

    from kazma_core.db.row_security import _owner_conninfo

    with psycopg.connect(_owner_conninfo(_bounded(url, dbname=name)), autocommit=True,
                         connect_timeout=10) as conn:
        strangers = _template_strangers(conn)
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
    happened. Every statement on it, and on the maker's connection, is
    bounded (:data:`STATEMENT_TIMEOUT_MS`, unless the address sets its
    own). The connection that makes it turns its idle-session timeout
    off (:data:`_NO_IDLE_TIMEOUT`), holds its maker's lock
    (:data:`_MAKERS_LOCK`) until it is dropped, and first drops what a
    stopped process left (:func:`_drop_leftovers`). A login that may not
    create a database is :class:`CreateDatabaseRefused`. Raises what the
    driver raises."""
    import psycopg
    from psycopg import errors, sql
    from psycopg.conninfo import make_conninfo

    from kazma_core.db.row_security import _own_options, _owner_conninfo

    name = _scratch_name(time.time())
    own = _named_database(url)
    _assert_scratch(name, own)
    refused = CreateDatabaseRefused("Kazma's login may not create a database (it has no CREATEDB): the reference "
                                    "has nowhere to be made")
    with psycopg.connect(_owner_conninfo(_bounded(url)), autocommit=True, connect_timeout=10) as maker:
        maker.execute(_NO_IDLE_TIMEOUT)  # it sits idle, holding the lock, while the makers run
        maker.execute(_MAKERS_LOCK, (name,))
        _drop_leftovers(maker, own)
        superuser, may_create = _login(maker)
        if not may_create:
            raise refused
        template = _template_for(maker, vectors, superuser)
        try:
            maker.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.SQL("template0") if template == "template0" else sql.Identifier(template)))
        except errors.InsufficientPrivilege as exc:  # CREATEDB taken away since the catalog was read
            raise refused from exc
        try:
            if template == VECTOR_TEMPLATE:
                _check_template(url, name)
            options = (_STATEMENT_BOUND, _own_options(url), f"-c search_path={MAKERS_PATH}")
            yield make_conninfo(url, dbname=name, options=" ".join(part for part in options if part))
        finally:
            _drop_scratch(maker, url, name)


def _drop_scratch(maker: Any, url: str, name: str) -> None:
    """Drop the scratch database *name* on the maker's own connection (its
    lock still held), else on a new one; one that cannot be dropped is no
    one's once the maker's connection closes, and the next maker drops it."""
    import psycopg
    from psycopg import sql

    from kazma_core.db.row_security import _owner_conninfo

    drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    try:
        maker.execute(drop)
        return
    except psycopg.Error:
        logger.debug("[row_security] the maker's connection could not drop %s; trying a new one", name,
                     exc_info=True)
    try:
        with psycopg.connect(_owner_conninfo(_bounded(url)), autocommit=True, connect_timeout=10) as conn:
            conn.execute(drop)
    except psycopg.Error:
        logger.warning("[row_security] the reference's scratch database %s could not be dropped: the next "
                       "reference Kazma makes drops it", name, exc_info=True)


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
    """LangGraph's checkpoint tables, made by the saver's own ``setup()`` on
    a loop of its own (``eventloop.run_coroutine_sync``; a selector loop:
    psycopg's async connections refuse Windows' Proactor loop). Wherever it
    is called: the look's thread and a command have no loop, but a start
    reaches it from ``create_app()``, which uvicorn's factory calls on the
    server's loop -- there ``asyncio.Runner`` raised "Cannot run the event
    loop while another loop is running", and the lock never armed at a real
    start (2026-12-05)."""
    from kazma_core.checkpoints_pg import close_postgres_checkpointer, open_postgres_checkpointer
    from kazma_core.eventloop import run_coroutine_sync

    async def _setup() -> None:
        saver = await open_postgres_checkpointer(dsn, max_size=REFERENCE_POOL_MAX)
        await close_postgres_checkpointer(saver)

    run_coroutine_sync(_setup(), selector=True, name="kazma-reference-checkpoints")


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
