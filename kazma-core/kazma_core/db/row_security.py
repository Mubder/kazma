"""The second lock's rules on Kazma's Postgres tables (Spaces S4-01, step 2).

The second lock (design: ``.claude/briefs/SPACES_S4_01_DESIGN.md``; its review
and the decisions win where they differ) lets a statement run in one space see
and change that space's rows only, whatever its ``WHERE`` says. This module
holds what the database needs for it, and nothing uses it at run time yet:

* :data:`RULES` -- one rule for every table of ``pg_backup.KAZMA_PG_TABLES``,
  and for pgvector's table under the name the settings give it (review M9). A
  table is a space's (a policy and the rights :data:`SPACE_ROLE` has on it),
  a narrow grant (the intake mutex), or the install's (no grant: the space
  role gets "permission denied", never rows). A row's space is one expression
  for every table, ``COALESCE(NULLIF(x, ''), 'default')`` (review M6): an
  empty space is the owner's, as the code reads it today.
* :data:`SPACE_ROLE`, ``kazma_space``: may not sign in, owns nothing, is a
  member of nothing; Kazma's login is a member of it. It is made by
  ``deploy/postgres/kazma_app_role.sql`` (setup, the upgrade, the move, the
  emptied database: review M11), or here when the login may make roles.
* the policy calls ``kazma_space_id()`` (``pg_backup.KAZMA_PG_FUNCTIONS``),
  which raises when no space is set for the transaction (decision 2), so a
  statement that forgot to say its space fails instead of finding nothing.
* :func:`check` -- the catalog against the rules, both ways, read-only:
  the space role's rights on each table, whole or on a single column; each
  policy, Kazma's by what it depends on (by OID); the policy function as
  Kazma's, with no setting of its own; rewrite rules and triggers on a
  rule's table that are not Kazma's; SECURITY DEFINER functions the space
  role may run; and what it may reach outside ``public``.
* :func:`remove_opening` -- what opens a space's rows beyond the rules and
  is Kazma's to take away as the tables' owner (a permissive policy that
  applies to the space role, PUBLIC's rights on a table or its columns,
  the space role's own grants beyond the rules, the schema's CREATE, the
  role's SUPERUSER or BYPASSRLS); the armed lock's 15-minute look runs it.
* :func:`apply` -- what is missing, as the owner of the tables only (a login
  that owns nothing would blind the install: the way back), one table per
  transaction under the schema lock with a short lock wait and one budget
  for the pass (review M15). A table that could not be taken is left and said.
* :func:`space_rows` (review M6) and :func:`prove` -- every row's space is one
  the registry knows; on a connection as the space role each policy table is
  under row security, raises with nothing set, and shows nothing of a space
  that does not exist.
* :func:`space_conninfo` -- the one function that builds the space
  connection's address (decision 5; review M10: the address's own options and
  ``PGOPTIONS`` kept, then :data:`PINNED_OPTIONS` -- its names resolve in
  ``public``, and no space is set until a checkout sets one -- the role
  last).

Spaces off is unchanged: nothing here runs at start. The two places that make
tables -- ``pg_schema.ensure_schema`` and the checkpointer's ``setup()`` --
put a new table's rule in place only after :func:`apply` succeeded in this
process (:func:`in_place`) and only in a database that holds Kazma's rules
already (review H3). Arming (the space pool, the checkout's rule) is the
later steps' (3 to 6).

Policies are ``TO PUBLIC`` and enabled, never forced: every Kazma dump is
``--no-owner --no-privileges`` and restores where the role does not exist,
and the owner (backups, restores, the upgrade, an older build) sees every row
as today. Grants are lost on a restore; :func:`apply` puts them back.
"""

from __future__ import annotations

import contextvars
import logging
import os
import re
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from kazma_core.db.pg_backup import KAZMA_PG_FUNCTIONS
from kazma_core.db.pg_schema import SCHEMA_LOCK_KEY

logger = logging.getLogger(__name__)

__all__ = [
    "DOCUMENT_TABLE_BACKENDS",
    "FINDING_DIFFERS",
    "FINDING_LACKS",
    "REFERENCE_REASONS",
    "RULES",
    "SPACE_ROLE",
    "apply",
    "check",
    "in_place",
    "prove",
    "reference_reason",
    "remove_opening",
    "rules",
    "space_rows",
]

#: The role a space's connection runs as.
SPACE_ROLE = "kazma_space"
#: The setting that names the space of a transaction.
SPACE_SETTING = "kazma.space"
#: The function every policy compares with; raises when no space is set.
SPACE_FUNCTION = "kazma_space_id"
#: The one policy Kazma puts on each space's table.
POLICY = "kazma_space_rows"
#: The checkpoint tables' space (review L9), filled by its default.
SPACE_COLUMN = "space_id"

#: What puts a missing piece in place.
_APPLY = "python scripts/row_security.py apply"

#: The owner's space: an empty or missing space is the owner's (N19).
_OWNER_SPACE = "default"

_SPACE = "space"      # a policy: the row's space against the transaction's
_GRANT = "grant"      # rights, no policy (one row that every space locks)
_INSTALL = "install"  # the install's: no grant, no policy

_ALL = ("SELECT", "INSERT", "UPDATE", "DELETE")
_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


@dataclass(frozen=True)
class Rule:
    """What one table is: whose rows, and what the space role may do."""

    kind: str
    space: str = ""
    rights: tuple[str, ...] = ()
    column: str = ""
    own: tuple[str, ...] = ()
    why: str = ""

    @property
    def expression(self) -> str:
        """A row's space (review M6: one rule for every table)."""
        return f"COALESCE(NULLIF({self.space}, ''), '{_OWNER_SPACE}')"


def _space(space: str = "tenant_id", rights: tuple[str, ...] = _ALL, **kw: Any) -> Rule:
    return Rule(_SPACE, space=space, rights=rights, **kw)


def _install(why: str) -> Rule:
    return Rule(_INSTALL, why=why)


#: Every table of ``pg_backup.KAZMA_PG_TABLES``, and its rule. Rights per
#: table (review M12): what is written once and read after (audit and job
#: events) may not be changed or deleted by a space, since the audit prune's
#: switch is a setting any role may set; a reservation is the intake's own.
RULES: dict[str, Rule] = {
    # The checkpointer (LangGraph): the thread's space, a column of Kazma's.
    "checkpoints": _space(SPACE_COLUMN, column=SPACE_COLUMN),
    "checkpoint_blobs": _space(SPACE_COLUMN, column=SPACE_COLUMN),
    "checkpoint_writes": _space(SPACE_COLUMN, column=SPACE_COLUMN),
    "checkpoint_migrations": _install("LangGraph's schema version, the install's"),
    # The shared stores.
    "kazma_settings": _install("one key space for the install, every space's keys (decision 4)"),
    "kazma_chat_sessions": _space(),
    "kazma_swarm_tasks": _space("metadata->>'tenant_id'"),
    "kazma_swarm_worker_metrics": _install("the install's workers"),
    "kazma_platform_users": _install("no code reads or writes it"),
    "kazma_web_sessions": _install("no code reads or writes it"),
    # Documents.
    "document_jobs": _space(),
    "document_job_events": _space(rights=("SELECT", "INSERT")),
    "document_intake_reservations": _space(rights=("SELECT",)),
    "document_intake_mutex": Rule(_GRANT, rights=("SELECT", "UPDATE"),
                                  why="one row: the enqueue of a space's job locks it"),
    "documents": _space(),
    "document_blobs": _space(rights=("SELECT", "INSERT", "UPDATE")),
    "document_versions": _space(),
    "document_artifacts": _space(),
    "document_acl": _space(),
    "document_tombstones": _space(),
    "document_chunks": _space(),
    "document_audit_events": _space(rights=("SELECT", "INSERT"), own=("system",)),
    # The memory mirror.
    "kazma_episodes": _space(),
    "kazma_beliefs": _space(),
}

#: pgvector's table: made by the memory backend when it is used, under the
#: name the settings give it (review M9), so it is keyed by that name.
_VECTOR_RULE = _space(why="pgvector: memory's vectors")

#: The checkpointer's tables (``open_postgres_checkpointer`` puts their rules
#: in place after LangGraph's ``setup()`` makes them).
_CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations")


def _role_sql_rights() -> str:
    """The rights block of ``deploy/postgres/kazma_app_role.sql``, from
    :data:`RULES` (the file holds it between its ``rights`` markers; the gate
    compares them)."""
    return ",\n".join(f"        ('{table}', '{rule.kind}', '{', '.join(rule.rights)}')"
                      for table, rule in RULES.items())


def rules(vector_table: str | None = None) -> dict[str, Rule]:
    """:data:`RULES`, with pgvector's table under *vector_table* when named."""
    out = dict(RULES)
    if vector_table and vector_table not in out:
        out[vector_table] = _VECTOR_RULE
    return out


def _configured_vector_table() -> str | None:
    """pgvector's table name when memory's vectors are on pgvector, else None."""
    try:
        from kazma_core.memory.backends import get_backends_cfg, pgvector_table
    except ImportError:  # memory is an optional part
        return None
    return pgvector_table(get_backends_cfg())


# ── the space connection's address ──────────────────────────────────────


def _role_option() -> str:
    return f"-c role={SPACE_ROLE}"


#: What a space connection holds from its start, whatever the address, the
#: environment, the database's or a role's defaults say (S4-01 step 6
#: review): its names resolve in the schema ``public`` alone (with Postgres'
#: own catalog first, and the session's temporary schema last, so a
#: temporary table never answers for a rule's), so no other schema's object
#: of the same name answers a space's statement, and no space is set until a
#: checkout sets one. A
#: client's start option outranks ``ALTER DATABASE ... SET`` and ``ALTER
#: ROLE ... SET``.
PINNED_OPTIONS = ("search_path=public,pg_temp", f"{SPACE_SETTING}=")
#: The path the rules' own connections read the catalog with (the fourth
#: review): Postgres' catalog first and alone, a session's temporary schema
#: last, so no relation or function of ``public`` answers a catalog read
#: whatever a login's or a database's default path says.
CATALOG_PATH = "pg_catalog,pg_temp"


def _own_options(url: str, environ: Mapping[str, str] | None = None) -> str:
    """The address's own ``options``, else ``PGOPTIONS`` (a timeout)."""
    from psycopg.conninfo import conninfo_to_dict

    env = os.environ if environ is None else environ
    own = str(conninfo_to_dict(url).get("options") or "").strip()
    return own or str(env.get("PGOPTIONS") or "").strip()


def _owner_conninfo(url: str, environ: Mapping[str, str] | None = None) -> str:
    """The rules' own connection's address: *url* with its own options and
    the catalog path pinned last (:data:`CATALOG_PATH`)."""
    from psycopg.conninfo import make_conninfo

    return make_conninfo(url, options=f"{_own_options(url, environ)} -c search_path={CATALOG_PATH}".strip())


def space_conninfo(url: str, environ: Mapping[str, str] | None = None) -> str:
    """The space connection's address: *url* with the role as a start option.

    The address's own ``options`` and ``PGOPTIONS`` (a timeout) stay; then
    :data:`PINNED_OPTIONS`, so neither can point a name or a space anywhere
    else; the role comes last, so nothing before it can name another (review
    M10). One function, so a second login for the space role (the design's
    E, a later item) changes only this.
    """
    from psycopg.conninfo import make_conninfo

    pinned = " ".join(f"-c {option}" for option in PINNED_OPTIONS)
    options = f"{_own_options(url, environ)} {pinned} {_role_option()}".strip()
    return make_conninfo(url, options=options)


# ── connections: the install's own sign-ins (path 5 of the design) ──────


def _owner_connect(url: str, *, autocommit: bool = False) -> Any:
    """The owner's connection, for the rules' own reads and changes: its
    catalog path pinned (:func:`_owner_conninfo`)."""
    import psycopg

    return psycopg.connect(_owner_conninfo(url), autocommit=autocommit, connect_timeout=10)


@contextmanager
def _pinned_path(cur: Any) -> Iterator[None]:
    """The catalog path for the block, on a cursor of the caller's (a
    store's transaction, ``apply_made_tables``), and the caller's own given
    back after it. Set for the transaction only: a block that fails leaves
    the transaction to its rollback, which takes the setting back too (a
    statement sent after a failure would hide the failure)."""
    held = _one(cur, "SELECT pg_catalog.current_setting('search_path')")
    cur.execute("SELECT pg_catalog.set_config('search_path', %s, true)", (CATALOG_PATH,))
    yield
    cur.execute("SELECT pg_catalog.set_config('search_path', %s, true)", (str(held),))


def _space_connect(url: str) -> Any:
    """A connection as the space role, for :func:`prove` only."""
    import psycopg

    return psycopg.connect(space_conninfo(url), autocommit=False, connect_timeout=10)


def _one(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur.execute(sql, params or None)
    row = cur.fetchone()
    if row is None:
        return None
    return next(iter(row.values())) if isinstance(row, dict) else row[0]


def _rows(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """*sql*'s rows as tuples, whatever rows the caller's cursor gives: a
    store's dict-row cursor reaches here through ``apply_made_tables``. A
    dict row keeps one column of two of one name, so a read whose row came
    back short is refused, never read with a column missing (S4-01 step 5:
    the two ``pg_get_expr`` of ``_policies``); every query here names each
    column once."""
    cur.execute(sql, params or None)
    rows = cur.fetchall()
    if rows and isinstance(rows[0], dict) and len(rows[0]) != len(cur.description or ()):
        raise ValueError(f"a catalog read names two columns alike, and a dict row keeps one: {sql[:80]}")
    return [tuple(r.values()) if isinstance(r, dict) else tuple(r) for r in rows]


def _quoted(table: str) -> str:
    return 'public."' + table.replace('"', '""') + '"'


def _policy_match(rule: Rule) -> str:
    """The policy's comparison: the row's space and the transaction's, both
    in the collation ``C`` and by Postgres' own ``=`` named whole -- a
    column's own collation or an operator on the path never decides it
    (S4-01 step 6, the sixth review)."""
    return (f"COALESCE(NULLIF(({rule.space}) COLLATE \"C\", ''), '{_OWNER_SPACE}') OPERATOR(pg_catalog.=) "
            f"((SELECT public.{SPACE_FUNCTION}()) COLLATE \"C\")")


def _policy_sql(table: str, rule: Rule) -> str:
    match = _policy_match(rule)
    return (f"CREATE POLICY {POLICY} ON {_quoted(table)} AS PERMISSIVE FOR ALL TO PUBLIC "
            f"USING ({match}) WITH CHECK ({match})")


def _printed_space(rule: Rule) -> str:
    """A row's space in a policy as Postgres prints it back: a column by its
    name, a JSON field as ``(column ->> 'field'::text)``."""
    if re.fullmatch(r"[a-z_][a-z0-9_]*", rule.space):
        return rule.space
    found = re.fullmatch(r"([a-z_][a-z0-9_]*)->>'([a-z_][a-z0-9_]*)'", rule.space)
    if found:
        return f"({found.group(1)} ->> '{found.group(2)}'::text)"
    raise ValueError(f"no printed form for a row's space {rule.space!r}: add it here")


def _printed_policy(rule: Rule) -> str:
    """The rule's policy text exactly as Postgres prints it back, read with
    the catalog path pinned (:data:`CATALOG_PATH`)."""
    return (f"(COALESCE(NULLIF(({_printed_space(rule)} COLLATE \"C\"), ''::text), '{_OWNER_SPACE}'::text) = "
            f"(( SELECT public.{SPACE_FUNCTION}() AS {SPACE_FUNCTION}) COLLATE \"C\"))")


def _same_expression(stored: str | None, rule: Rule) -> bool:
    """A policy's stored text against the rule's, exactly as Postgres prints
    it back on the pinned path (the fifth review: a text compared with its
    case, quotes and spaces folded let a policy of another meaning pass)."""
    return stored == _printed_policy(rule)


# ── the catalog against the rules ───────────────────────────────────────


@dataclass(frozen=True)
class Finding:
    """One way the database differs from the rules."""

    subject: str
    problem: str
    fix: str = ""
    blocking: bool = True
    #: Why, as a code, where the page words it in English and Arabic (one of
    #: :data:`REFERENCE_REASONS`); "" for the rest, said in the log's words.
    reason: str = ""
    #: What kind of difference from Kazma's own schema, for a reader that
    #: must not match the words (they change with the install, 2026-12-06):
    #: :data:`FINDING_LACKS`, :data:`FINDING_DIFFERS`, or "".
    kind: str = ""


#: A table lacks an object Kazma makes (a note: never blocking).
FINDING_LACKS = "lacks"
#: A table holds an object Kazma does not make, or one that differs.
FINDING_DIFFERS = "differs"


#: The subject of a finding about Kazma's own schema made beside the real
#: one (``db.reference_schema``).
REFERENCE_SUBJECT = "Kazma's reference schema"
#: Why the reference could not be made, as a code: the login may not create
#: a database; pgvector's table is compared and the server has no vector
#: template; the template is not one a superuser made as the script does, or
#: a copy of it holds more than pgvector (or lacks it); the space role does
#: not exist on the server (roles are the server's, so the rules cannot be
#: put in place in the scratch database either: said as that, not as
#: "could not be made", 2026-12-05); anything else (the log says it). The
#: arming, the look and the precondition pass it on, and the People page and
#: the Dashboard word it (``settings.people_pre_why.*``).
REFERENCE_NO_CREATEDB, REFERENCE_NO_TEMPLATE, REFERENCE_TEMPLATE, REFERENCE_NO_ROLE, REFERENCE_FAILED = (
    "reference_no_createdb", "reference_no_template", "reference_template", "reference_no_role",
    "reference_failed")
REFERENCE_REASONS = (REFERENCE_NO_CREATEDB, REFERENCE_NO_TEMPLATE, REFERENCE_TEMPLATE, REFERENCE_NO_ROLE,
                     REFERENCE_FAILED)


def reference_reason(found: Iterable[Finding]) -> str:
    """The code of a blocking finding that says the reference could not be
    made, or "": without it nothing else could be compared, so it is the
    first thing to close."""
    return next((f.reason for f in found if f.blocking and f.reason in REFERENCE_REASONS), "")


def _present(cur: Any, names: Iterable[str]) -> list[str]:
    return [t for t in names if _one(cur, "SELECT pg_catalog.to_regclass(%s) IS NOT NULL", (_quoted(t),))]


def _role_row(cur: Any) -> tuple[Any, ...] | None:
    found = _rows(cur, "SELECT oid, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls, "
                       "rolinherit, rolreplication FROM pg_catalog.pg_roles WHERE rolname = %s", (SPACE_ROLE,))
    return found[0] if found else None


def _version(cur: Any) -> int:
    return int(_one(cur, "SELECT current_setting('server_version_num')::int"))


def _role_findings(cur: Any) -> list[Finding]:
    role = _role_row(cur)
    if role is None:
        return [Finding(SPACE_ROLE, "the role does not exist",
                        "run deploy/postgres/kazma_app_role.sql as the superuser (kazma setup postgres does)")]
    out: list[Finding] = []
    attrs = dict(zip(("login", "superuser", "createdb", "createrole", "bypassrls", "inherit", "replication"),
                     role[1:], strict=True))
    wrong = sorted(name for name, on in attrs.items() if on)
    if wrong:
        out.append(Finding(SPACE_ROLE, f"the role may {', '.join(wrong)}",
                           "run deploy/postgres/kazma_app_role.sql as the superuser"))
    parents = [r[0] for r in _rows(cur, "SELECT b.rolname FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles b ON b.oid = m.roleid "
                                        "WHERE m.member = %s ORDER BY 1", (role[0],))]
    if parents:
        out.append(Finding(SPACE_ROLE, f"the role is a member of {', '.join(parents)}: it would count as them",
                           "run deploy/postgres/kazma_app_role.sql as the superuser"))
    wrong = _membership(cur, role[0])
    if wrong:
        out.append(Finding(SPACE_ROLE, f"Kazma's login {wrong}",
                           "run deploy/postgres/kazma_app_role.sql as the superuser, or apply as a login that may "
                           "grant the role"))
    return out


_LOGIN = "(SELECT oid FROM pg_catalog.pg_roles WHERE rolname = session_user)"


def _membership(cur: Any, role_oid: Any) -> str:
    """How Kazma's login holds the space role: ``""`` when as it must (it may
    switch to it and inherits none of its rights), else what is wrong. One
    answer, read from ``pg_auth_members`` for every grant: ``pg_has_role``
    says yes for a superuser always, and on PostgreSQL 16 for a CREATEROLE
    login's own automatic grant, which has no SET (step 2 review M2)."""
    if _version(cur) >= 160000:
        grants = _rows(cur, f"SELECT inherit_option, set_option FROM pg_catalog.pg_auth_members "  # noqa: S608  # nosec B608 - a fixed sub-select
                            f"WHERE roleid = %s AND member = {_LOGIN}", (role_oid,))
        if any(inherit for inherit, _set in grants):
            return "holds the role with INHERIT"
        if not any(may_set for _inherit, may_set in grants):
            return "is not a member of the role with SET"
        return ""
    held = _one(cur, f"SELECT count(*) FROM pg_catalog.pg_auth_members WHERE roleid = %s AND member = {_LOGIN}",  # noqa: S608  # nosec B608 - a fixed sub-select
                (role_oid,))
    return "" if held else "is not a member of the role"


def _function_state(cur: Any) -> str:
    """``""`` when the policies' function is Kazma's, else what it is not:
    PL/pgSQL, its body, STABLE, PARALLEL SAFE, SECURITY INVOKER, and no
    setting of its own (a ``SET kazma.space`` on it would answer every call
    with that space)."""
    found = _rows(cur, "SELECT p.prosrc, p.provolatile, p.proparallel, p.prosecdef, p.proconfig IS NULL AS unset, "
                       "l.lanname::text AS lang FROM pg_catalog.pg_proc p "
                       "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
                       "WHERE p.oid = pg_catalog.to_regprocedure(%s)", (f"public.{SPACE_FUNCTION}()",))
    if not found:
        return "the function does not exist"
    src, volatile, parallel, definer, unset, lang = found[0]
    if (_body(KAZMA_PG_FUNCTIONS[SPACE_FUNCTION]) != str(src).strip() or volatile != "s" or parallel != "s"
            or definer or not unset or lang != "plpgsql"):
        return "the function is not Kazma's"
    return ""


def _function_findings(cur: Any) -> list[Finding]:
    name = f"public.{SPACE_FUNCTION}()"
    state = _function_state(cur)
    if state:
        return [Finding(name, state, _APPLY)]
    out: list[Finding] = []
    if _role_row(cur) is not None and not _one(cur, "SELECT pg_catalog.has_function_privilege(%s, %s, 'EXECUTE')",
                                               (SPACE_ROLE, name)):
        out.append(Finding(name, "the space role may not run the function its policies call", _APPLY))
    return out


def _public_findings(cur: Any) -> list[Finding]:
    """Each function of Kazma's PUBLIC may run: a note (step 2 review L3)."""
    return [Finding(name, "PUBLIC may run the function: a reader that may run no function is refused "
                          "Kazma's database", _APPLY, blocking=False) for name in _public_functions(cur)]


def _public_functions(cur: Any) -> list[str]:
    """Kazma's functions there are that PUBLIC may run."""
    return [name for name in (f"public.{fn}()" for fn in KAZMA_PG_FUNCTIONS) if _public_may_run(cur, name)]


def _body(ddl: str) -> str:
    return ddl.split("$space$")[1].strip()


#: The rights a grant on single columns can give.
_COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")


def _table_rights(cur: Any, table: str) -> set[str]:
    """What the space role may do on *table*: on the whole table, or on any
    one of its columns (a column's grant is not in the table's ACL), held
    itself, through PUBLIC or through a role it is a member of."""
    whole = {p for p in _PRIVILEGES
             if _one(cur, "SELECT pg_catalog.has_table_privilege(%s, pg_catalog.to_regclass(%s), %s)", (SPACE_ROLE, _quoted(table), p))}
    return whole | {p for p in _COLUMN_PRIVILEGES if p not in whole and _one(
        cur, "SELECT pg_catalog.has_any_column_privilege(%s, pg_catalog.to_regclass(%s), %s)", (SPACE_ROLE, _quoted(table), p))}


def _direct_rights(cur: Any, table: str) -> set[str]:
    return {r[0] for r in _rows(
        cur, "SELECT a.privilege_type FROM pg_catalog.pg_class c, aclexplode(c.relacl) a "
             "WHERE c.oid = pg_catalog.to_regclass(%s) AND a.grantee = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)",
        (_quoted(table), SPACE_ROLE))}


def _column_rights(cur: Any, table: str, *, public: bool) -> list[str]:
    """Grants on single columns of *table*, as ``column: PRIVILEGE``:
    PUBLIC's (*public*), else the space role's own. The rules grant whole
    tables only, so each is beyond them; a column's grant is in
    ``pg_attribute.attacl``, never in the table's ACL."""
    grantee = "0" if public else "(SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)"
    params: tuple[Any, ...] = (_quoted(table),) if public else (_quoted(table), SPACE_ROLE)
    return [f"{column}: {privilege}" for column, privilege in _rows(
        cur, "SELECT a.attname::text AS col, x.privilege_type FROM pg_catalog.pg_attribute a, aclexplode(a.attacl) x "  # noqa: S608  # nosec B608 - a fixed sub-select
             "WHERE a.attrelid = pg_catalog.to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped "
             f"AND a.attacl IS NOT NULL AND x.grantee = {grantee} ORDER BY 1, 2", params)]


def _policies(cur: Any, table: str) -> list[tuple[Any, ...]]:
    return _rows(cur, "SELECT polname, polcmd, polpermissive, polroles = '{0}'::oid[] AS to_public, "
                      "pg_get_expr(polqual, polrelid) AS qual, pg_get_expr(polwithcheck, polrelid) AS checked, "
                      "polroles::int8[] AS roles "
                      "FROM pg_catalog.pg_policy WHERE polrelid = pg_catalog.to_regclass(%s) ORDER BY polname", (_quoted(table),))


def _beyond_the_rule(cur: Any, table: str) -> list[str]:
    """What Kazma's policy on *table* depends on beyond its rule: anything
    but the table itself and ``public.kazma_space_id()``, read by OID from
    ``pg_depend`` (Postgres' own functions and operators are pinned, never
    recorded). Its printed text names a function of another schema as if
    it were Kazma's when that schema is on the reader's search path; its
    dependencies never do (S4-01 step 6 review)."""
    # pg_identify_object's identity names the schema whatever the search
    # path: pg_describe_object leaves out one the reader can see.
    return [r[0] for r in _rows(
        cur, "SELECT DISTINCT o.type || ' ' || o.identity AS what FROM pg_catalog.pg_policy p "
             "JOIN pg_catalog.pg_depend d ON d.classid = 'pg_catalog.pg_policy'::regclass AND d.objid = p.oid "
             "CROSS JOIN LATERAL pg_catalog.pg_identify_object(d.refclassid, d.refobjid, 0) o "
             "WHERE p.polrelid = pg_catalog.to_regclass(%s) AND p.polname = %s "
             "AND NOT (d.refclassid = 'pg_catalog.pg_class'::regclass AND d.refobjid = p.polrelid) "
             "AND NOT (d.refclassid = 'pg_catalog.pg_proc'::regclass AND d.refobjid = pg_catalog.to_regprocedure(%s)) ORDER BY 1",
        (_quoted(table), POLICY, f"public.{SPACE_FUNCTION}()"))]


def _policy_is_the_rules(cur: Any, table: str, rule: Rule, ours: tuple[Any, ...]) -> bool:
    """Kazma's policy *ours* (a :func:`_policies` row) is the rule's: every
    command, to PUBLIC, permissive, its text the rule's and depending on
    nothing else."""
    _name, cmd, permissive, public, qual, checked = ours[:6]
    return (cmd == "*" and bool(permissive) and bool(public) and _same_expression(qual, rule)
            and _same_expression(checked, rule) and not _beyond_the_rule(cur, table))


def _space_role_reach(cur: Any) -> set[int]:
    """The roles a policy applies to the space role through: PUBLIC (0),
    the role itself, and each role it is a member of."""
    role = _role_row(cur)
    if role is None:
        return {0}
    return {0} | {int(r[0]) for r in _rows(cur, "SELECT oid::int8 FROM pg_catalog.pg_roles WHERE pg_catalog.pg_has_role(%s, oid, 'MEMBER')",
                                           (SPACE_ROLE,))}


def _opening_policies(cur: Any, table: str) -> tuple[list[str], list[str]]:
    """The policies on *table* that are not Kazma's, as (those that widen
    what the space role sees: PERMISSIVE and applying to it; the rest:
    RESTRICTIVE, or for other roles only, which open nothing)."""
    reach = _space_role_reach(cur)
    opening: list[str] = []
    other: list[str] = []
    for row in _policies(cur, table):
        if row[0] == POLICY:
            continue
        roles = {int(r) for r in (row[6] or ())}
        (opening if row[2] and roles & reach else other).append(str(row[0]))
    return opening, other


def _rewrite_rules(cur: Any, table: str) -> list[str]:
    """The rewrite rules on *table* (a view's own ``_RETURN`` aside): a
    rule's actions run as the table's owner, past every policy, and Kazma
    makes none."""
    return [r[0] for r in _rows(cur, "SELECT rulename::text FROM pg_catalog.pg_rewrite WHERE ev_class = pg_catalog.to_regclass(%s) "
                                     "AND rulename <> '_RETURN' ORDER BY 1", (_quoted(table),))]


#: The functions of Kazma's own that a space's statement runs without naming
#: them: the policies' and the audit guard's. Each must be Kazma's as
#: ``KAZMA_PG_FUNCTIONS`` writes it (:func:`_own_function_findings`).
_OWN_IMPLICIT = (SPACE_FUNCTION, "kazma_document_audit_guard")

#: Postgres' own objects have OIDs below this (``FirstNormalObjectId``).
_FIRST_USER_OID = 16384
#: The extensions whose objects Kazma's tables may use and its statements
#: may reach in ``public``: pgvector's (memory's vectors). Only their
#: objects a superuser owns (:func:`_trusted_members`).
_NAMED_EXTENSIONS = ("vector",)
#: Each catalog's owner column, where it has one (a method has none: only a
#: superuser makes one; a cast neither: its function's owner is read, and a
#: cast with no function is trusted only in an extension a superuser owns).
_OWNER_COLUMN = {"pg_type": "typowner", "pg_opclass": "opcowner", "pg_proc": "proowner",
                 "pg_operator": "oprowner", "pg_am": "", "pg_cast": ""}


def _dollar_body(ddl: str) -> str:
    """The body of one ``CREATE FUNCTION`` of ``KAZMA_PG_FUNCTIONS``, between
    its dollar quotes."""
    found = re.search(r"AS\s+(\$\w*\$)(.*?)\1", ddl, re.S)
    return found.group(2).strip() if found else ""


def _trusted_members(cur: Any, catalog: str) -> set[int]:
    """The OIDs in *catalog* (a key of :data:`_OWNER_COLUMN`) that belong to
    a named extension (:data:`_NAMED_EXTENSIONS`) and that a superuser owns
    (the fifth review). Kazma's login owns its database and may make a
    trusted extension and add its own objects to it (``ALTER EXTENSION
    ... ADD``): membership alone says nothing, an extension's own objects
    are made as the bootstrap superuser."""
    owner = _OWNER_COLUMN[catalog]
    if catalog == "pg_cast":
        owned = ("CASE WHEN o.castfunc = 0 THEN EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid = e.extowner "
                 "AND r.rolsuper) ELSE EXISTS (SELECT 1 FROM pg_catalog.pg_proc f JOIN pg_catalog.pg_roles r "
                 "ON r.oid = f.proowner WHERE f.oid = o.castfunc AND r.rolsuper) END")
    elif owner:
        owned = f"EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid = o.{owner} AND r.rolsuper)"  # noqa: S608  # nosec B608 - a column name of _OWNER_COLUMN
    else:
        owned = "true"
    return {int(r[0]) for r in _rows(
        cur, f"SELECT o.oid::int8 FROM pg_catalog.{catalog} o JOIN pg_catalog.pg_depend d ON d.objid = o.oid "  # noqa: S608  # nosec B608 - a catalog name of _OWNER_COLUMN
             f"AND d.classid = 'pg_catalog.{catalog}'::pg_catalog.regclass AND d.deptype = 'e' "
             "JOIN pg_catalog.pg_extension e ON e.oid = d.refobjid "
             f"WHERE e.extname = ANY(%s::text[]) AND {owned}", (list(_NAMED_EXTENSIONS),))}


# ── what Kazma makes, compared by structure (S4-01 step 6, sixth review) ──
#
# A rule's table is compared with the same table Kazma makes in a database
# of its own (``db.reference_schema``): every column (type, typmod,
# collation, NOT NULL, identity, generated), default, constraint, index
# (method, classes, collations, options, expressions), trigger, policy and
# rule, each with every catalog edge (``pg_depend``) its expressions have,
# the table's own flags, what inherits it or is published with it, and
# every function, operator, collation and type those edges reach. An object
# more, or one that differs, holds a second person back; an object of
# Kazma's this database lacks (its store has not made it yet) is a note.
# The reference replaces a hand-kept list of Kazma's objects, and the
# printed text is never the only thing compared.

#: How a section's object is named in what the check says.
_SECTION_WORDS = {"columns": "the column", "defaults": "the default of", "constraints": "the constraint",
                  "indexes": "the index", "triggers": "the trigger", "policies": "the policy",
                  "rules": "the rule", "statistics": "the statistics object"}


def _edges(cur: Any, catalog: str, oid: Any) -> tuple[tuple[str, str, str], ...]:
    """Every ``pg_depend`` edge of one object (in *catalog*), by identity:
    its table's columns, a sequence, a function, an operator, a collation, a
    type. Postgres' own objects are pinned and recorded nowhere."""
    return tuple(sorted((str(k), str(i), str(d)) for k, i, d in _rows(
        cur, "SELECT o.type AS kind, o.identity AS ident, d.deptype::text AS dep FROM pg_catalog.pg_depend d "
             "CROSS JOIN LATERAL pg_catalog.pg_identify_object(d.refclassid, d.refobjid, d.refobjsubid) o "
             "WHERE d.classid = pg_catalog.to_regclass(%s) AND d.objid = %s", (f"pg_catalog.{catalog}", oid))))


def _identities(cur: Any, catalog: str, oids: Any) -> tuple[str, ...]:
    """The identities of *oids* in *catalog* (an index's classes, its
    collations), in order; 0 is none."""
    out: list[str] = []
    for oid in oids or ():
        if int(oid) == 0:
            out.append("")
            continue
        out.append(str(_one(cur, "SELECT (pg_catalog.pg_identify_object(pg_catalog.to_regclass(%s), %s, 0)).identity",
                            (f"pg_catalog.{catalog}", int(oid)))))
    return tuple(out)


def _reached(cur: Any, edges: Any) -> dict[tuple[str, str], tuple[Any, ...]]:
    """What each edge's function, operator, collation or type is: compared
    with Kazma's of the same identity."""
    out: dict[tuple[str, str], tuple[Any, ...]] = {}
    for kind, ident, _dep in edges:
        key = (kind, ident)
        if key in out:
            continue
        if kind == "function":
            found = _rows(cur, "SELECT l.lanname::text AS lang, p.prosrc, p.prosecdef, "
                               "pg_catalog.array_to_string(p.proconfig, ',') AS config, p.provolatile::text AS vol, "
                               "p.proparallel::text AS par, pg_catalog.format_type(p.prorettype, NULL) AS ret, "
                               "pg_catalog.pg_get_userbyid(p.proowner) AS owner FROM pg_catalog.pg_proc p "
                               "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
                               "WHERE p.oid = pg_catalog.to_regprocedure(%s)", (ident,))
        elif kind == "operator":
            found = _rows(cur, "SELECT o.oprcode::pg_catalog.regprocedure::text AS code, "
                               "pg_catalog.format_type(o.oprleft, NULL) AS lt, pg_catalog.format_type(o.oprright, NULL) "
                               "AS rt, pg_catalog.format_type(o.oprresult, NULL) AS res FROM pg_catalog.pg_operator o "
                               "WHERE o.oid = pg_catalog.to_regoperator(%s)", (ident,))
        elif kind == "collation":
            found = _rows(cur, "SELECT (pg_catalog.to_jsonb(k) - 'oid' - 'collnamespace' - 'collowner' - "
                               "'collversion')::text AS def FROM pg_catalog.pg_collation k "
                               "WHERE k.oid = pg_catalog.to_regcollation(%s)", (ident,))
        elif kind == "type":
            found = _rows(cur, "SELECT t.typtype::text AS kind, t.typinput::text AS input, t.typoutput::text AS output, "
                               "pg_catalog.format_type(t.typbasetype, t.typtypmod) AS base FROM pg_catalog.pg_type t "
                               "WHERE t.oid = pg_catalog.to_regtype(%s)", (ident,))
        else:
            continue
        out[key] = found[0] if found else ("(not found)",)
    return out


def _shape(cur: Any, table: str) -> dict[str, Any] | None:
    """*table*'s structure, by name and identity, read on the pinned catalog
    path: what :func:`_shape_differences` compares with Kazma's. None when
    the table is not there."""
    oid = _one(cur, "SELECT pg_catalog.to_regclass(%s)::oid::int8", (_quoted(table),))
    if oid is None:
        return None
    shape: dict[str, Any] = {"table": tuple(_rows(
        cur, "SELECT c.relkind::text AS kind, c.relpersistence::text AS keep, c.relrowsecurity, c.relforcerowsecurity, "
             "COALESCE((SELECT a.amname::text FROM pg_catalog.pg_am a WHERE a.oid = c.relam), '') AS am, "
             "COALESCE(pg_catalog.array_to_string(c.reloptions, ','), '') AS opts, c.relreplident::text AS ident "
             "FROM pg_catalog.pg_class c WHERE c.oid = %s", (oid,))[0])}
    shape["columns"] = {str(r[0]): tuple(r[1:]) for r in _rows(
        cur, "SELECT a.attname::text AS col, pg_catalog.format_type(a.atttypid, a.atttypmod) AS typ, "
             "COALESCE((SELECT (pg_catalog.pg_identify_object('pg_catalog.pg_collation'::pg_catalog.regclass, "
             "a.attcollation, 0)).identity WHERE a.attcollation <> 0), '') AS coll, a.attnotnull, "
             "a.attidentity::text AS idt, a.attgenerated::text AS gen, a.attndims FROM pg_catalog.pg_attribute a "
             "WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped", (oid,))}
    edges: list[tuple[str, str, str]] = []
    shape["defaults"] = {}
    for column, text, def_oid in _rows(
            cur, "SELECT a.attname::text AS col, pg_catalog.pg_get_expr(d.adbin, d.adrelid) AS text, d.oid::int8 AS id "
                 "FROM pg_catalog.pg_attrdef d JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid "
                 "AND a.attnum = d.adnum WHERE d.adrelid = %s", (oid,)):
        found = _edges(cur, "pg_attrdef", def_oid)
        edges += found
        shape["defaults"][str(column)] = (text, found)
    shape["constraints"] = {}
    for name, kind, deferrable, deferred, validated, text, con_oid, other in _rows(
            cur, "SELECT c.conname::text AS name, c.contype::text AS kind, c.condeferrable, c.condeferred, "
                 "c.convalidated, pg_catalog.pg_get_constraintdef(c.oid, true) AS text, c.oid::int8 AS id, "
                 "CASE WHEN c.conrelid <> %s THEN c.conrelid::pg_catalog.regclass::text ELSE '' END AS other "
                 "FROM pg_catalog.pg_constraint c WHERE c.conrelid = %s OR c.confrelid = %s", (oid, oid, oid)):
        found = _edges(cur, "pg_constraint", con_oid)
        edges += found
        shape["constraints"][f"{other}.{name}" if other else str(name)] = (kind, deferrable, deferred, validated, text,
                                                                           found)
    shape["indexes"] = {}
    for name, text, unique, primary, classes, collations, options, idx_oid in _rows(
            cur, "SELECT c.relname::text AS name, pg_catalog.pg_get_indexdef(i.indexrelid) AS text, i.indisunique, "
                 "i.indisprimary, i.indclass::oid[]::int8[] AS classes, i.indcollation::oid[]::int8[] AS colls, "
                 "i.indoption::int2[]::int4[] AS opts, i.indexrelid::int8 AS id FROM pg_catalog.pg_index i "
                 "JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid WHERE i.indrelid = %s", (oid,)):
        found = _edges(cur, "pg_class", idx_oid)
        edges += found
        shape["indexes"][str(name)] = (text, unique, primary, _identities(cur, "pg_opclass", classes),
                                       _identities(cur, "pg_collation", collations), tuple(options or ()), found)
    shape["triggers"] = {}
    for name, text, enabled, trg_oid in _rows(
            cur, "SELECT tgname::text AS name, pg_catalog.pg_get_triggerdef(oid, true) AS text, tgenabled::text AS en, "
                 "oid::int8 AS id FROM pg_catalog.pg_trigger WHERE tgrelid = %s AND NOT tgisinternal", (oid,)):
        found = _edges(cur, "pg_trigger", trg_oid)
        edges += found
        shape["triggers"][str(name)] = (text, enabled, found)
    shape["policies"] = {}
    for name, cmd, permissive, roles, qual, checked, pol_oid in _rows(
            cur, "SELECT p.polname::text AS name, p.polcmd::text AS cmd, p.polpermissive, "
                 "ARRAY(SELECT CASE WHEN r = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(r)::text END "
                 "FROM pg_catalog.unnest(p.polroles) r ORDER BY 1) AS roles, "
                 "pg_catalog.pg_get_expr(p.polqual, p.polrelid) AS qual, "
                 "pg_catalog.pg_get_expr(p.polwithcheck, p.polrelid) AS chk, p.oid::int8 AS id "
                 "FROM pg_catalog.pg_policy p WHERE p.polrelid = %s", (oid,)):
        found = _edges(cur, "pg_policy", pol_oid)
        edges += found
        shape["policies"][str(name)] = (cmd, permissive, tuple(roles or ()), qual, checked, found)
    shape["rules"] = {str(r[0]): str(r[1]) for r in _rows(
        cur, "SELECT rulename::text AS name, pg_catalog.pg_get_ruledef(oid, true) AS text FROM pg_catalog.pg_rewrite "
             "WHERE ev_class = %s AND rulename <> '_RETURN'", (oid,))}
    shape["statistics"] = {str(r[0]): str(r[1]) for r in _rows(
        cur, "SELECT stxname::text AS name, pg_catalog.pg_get_statisticsobjdef(oid) AS text "
             "FROM pg_catalog.pg_statistic_ext WHERE stxrelid = %s", (oid,))}
    shape["inherits"] = tuple(sorted(str(r[0]) for r in _rows(
        cur, "SELECT pg_catalog.format('%%s %%s', CASE WHEN inhparent = %s THEN 'inherited by' ELSE 'inherits' END, "
             "CASE WHEN inhparent = %s THEN inhrelid ELSE inhparent END::pg_catalog.regclass) AS what "
             "FROM pg_catalog.pg_inherits WHERE inhparent = %s OR inhrelid = %s", (oid, oid, oid, oid))))
    shape["publications"] = tuple(sorted(str(r[0]) for r in _rows(
        cur, "SELECT p.pubname::text FROM pg_catalog.pg_publication_rel r JOIN pg_catalog.pg_publication p "
             "ON p.oid = r.prpubid WHERE r.prrelid = %s", (oid,))))
    shape["reached"] = _reached(cur, edges)
    return shape


def _said(value: Any) -> str:
    """One object's structure, short: its printed text when it has one."""
    if isinstance(value, tuple):
        texts = [v for v in value if isinstance(v, str) and len(v) > 2]
        return texts[0] if texts else repr(value)[:160]
    return str(value)[:160]


def _shape_differences(table: str, real: dict[str, Any], kazmas: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """How *real* differs from Kazma's own shape of *table*: (what holds a
    second person back -- an object more, or one that differs -- and notes:
    an object of Kazma's this database lacks)."""
    if kazmas is None:
        return [f"Kazma's own schema has no table {table}: the reference did not make it"], []
    more: list[str] = []
    notes: list[str] = []
    if real["table"] != kazmas["table"]:
        more.append(f"the table's own settings ({real['table']!r}; Kazma's: {kazmas['table']!r})")
    for section, words in _SECTION_WORDS.items():
        mine, theirs = real[section], kazmas[section]
        for name in sorted(set(mine) - set(theirs)):
            more.append(f"{words} {name} ({_said(mine[name])}): not Kazma's")
        for name in sorted(set(theirs) - set(mine)):
            notes.append(f"{words} {name}: Kazma makes it, this database has none yet")
        for name in sorted(set(mine) & set(theirs)):
            if mine[name] != theirs[name]:
                more.append(f"{words} {name} differs from Kazma's ({_said(mine[name])}; Kazma's: "
                            f"{_said(theirs[name])})")
    for key, words in (("inherits", "inheritance"), ("publications", "publications")):
        if real[key] != kazmas[key]:
            more.append(f"{words}: {', '.join(real[key]) or 'none'} (Kazma's: {', '.join(kazmas[key]) or 'none'})")
    for (kind, ident), definition in sorted(real["reached"].items()):
        if (kind, ident) not in kazmas["reached"]:
            more.append(f"the {kind} {ident}, which one of its objects reaches: not Kazma's")
        elif kazmas["reached"][(kind, ident)] != definition:
            more.append(f"the {kind} {ident}, which one of its objects reaches, differs from Kazma's")
    return more, notes


#: Kazma's own shapes of the rules' tables, made once a process per server
#: and pgvector table (``db.reference_schema``): Kazma's code does not change
#: while it runs.
_references: dict[tuple[str, str, int], dict[str, Any]] = {}
_references_lock = threading.Lock()


#: The documents' tables, by the store whose backend decides whether this
#: install uses their Postgres copy (``documents.jobs_pg``): metadata (made
#: by ``repository_pg``) and jobs (``jobs_pg`` and the intake's
#: ``admission``). An install whose documents' metadata is on SQLite may
#: still hold the Postgres tables from an earlier start; the check said
#: "lacks what Kazma makes" of one it never reads (live, 2026-12-06).
DOCUMENT_TABLE_BACKENDS: dict[str, str] = {
    **dict.fromkeys(("documents", "document_blobs", "document_versions", "document_artifacts", "document_acl",
                     "document_tombstones", "document_chunks", "document_audit_events"), "metadata"),
    **dict.fromkeys(("document_jobs", "document_job_events", "document_intake_reservations",
                     "document_intake_mutex"), "jobs"),
}


def _unused_here(table: str) -> str:
    """Why this install does not use *table*'s Postgres copy, or "" when it
    does (or when the table is not one a setting moves to SQLite)."""
    store = DOCUMENT_TABLE_BACKENDS.get(table)
    if store is None:
        return ""
    from kazma_core.documents.jobs_pg import document_jobs_backend, document_metadata_backend

    backend = document_metadata_backend() if store == "metadata" else document_jobs_backend()
    if backend == "postgres":
        return ""
    return "documents' metadata is on SQLite" if store == "metadata" else "documents' jobs are on SQLite"


def _lacks_finding(table: str, notes: list[str]) -> Finding:
    """The note for a table that lacks an object of Kazma's: never blocking.
    A table this install does not use says so, not that it lacks."""
    why = _unused_here(table)
    if why:
        return Finding(table, f"not used on this install ({why}); its Postgres copy lacks what Kazma makes there "
                              f"when it is used: {'; '.join(notes)}", "", blocking=False, kind=FINDING_LACKS)
    return Finding(table, f"lacks what Kazma makes: {'; '.join(notes)}", "", blocking=False, kind=FINDING_LACKS)


def _vector_dimension(cur: Any, table: str | None) -> int:
    """pgvector's column size in the real table (an embedder's choice, not a
    drift): the reference's table is made with it."""
    if not table:
        return 0
    found = _one(cur, "SELECT a.atttypmod FROM pg_catalog.pg_attribute a WHERE a.attrelid = "
                      "pg_catalog.to_regclass(%s) AND a.attname = 'embedding' AND NOT a.attisdropped", (_quoted(table),))
    return int(found) if found and int(found) > 0 else 0


def _reference_shapes(url: str, all_rules: dict[str, Rule], vector_table: str | None,
                      dimension: int) -> dict[str, Any]:
    """Kazma's own shape of each rule's table: made in a scratch database on
    the server of *url* by Kazma's own makers and ``apply``, read on the
    pinned path, kept for the process. The makers run outside the
    availability state (``availability.elsewhere``): the scratch database is
    not Kazma's, so what fails there is no outage of it. Raises what making
    it raises."""
    key = (url, vector_table or "", dimension)
    with _references_lock:
        held = _references.get(key)
    if held is not None:
        return held
    from kazma_core.db import availability, reference_schema

    with availability.elsewhere("the second lock's reference schema"), \
            reference_schema.scratch_database(url, vectors=bool(vector_table)) as scratch:
        reference_schema.make(scratch, vector_table=vector_table or None, vector_dimension=dimension or None)
        done = apply(scratch, vector_table=vector_table or "", mark=False)
        if not done.complete:
            raise RuntimeError("the rules could not be put in place in the reference: "
                               + "; ".join([done.refused, *done.unresolved, *done.left]).strip("; "))
        with _owner_connect(scratch, autocommit=True) as conn, conn.cursor() as cur:
            shapes = {table: _shape(cur, table) for table in all_rules}
    with _references_lock:
        _references[key] = shapes
    return shapes


def _reference_errors() -> tuple[type[BaseException], ...]:
    """Everything making the reference can fail with, a sign-in refused, a
    pool's timeout and a closed pool included (``psycopg_pool``'s errors are
    ``psycopg.Error``'s): none is an outage of Kazma's own database, which
    the rules' reading on the owner's own connection says right after, if it
    is one. Besides the driver's: a refusal said in words (``RuntimeError``,
    a pool that could not open), a missing package, a file."""
    import psycopg

    return (psycopg.Error, RuntimeError, ValueError, ImportError, OSError)


def _reference_findings(cur: Any, url: str, all_rules: dict[str, Rule], present: list[str],
                        vector_table: str | None, *, role: bool = True) -> list[Finding]:
    """Each present rule's table against Kazma's own (:func:`_shape_differences`).
    pgvector's table is made in the reference only when this database has
    it: memory may name one on a server without pgvector, and its rule then
    has no table to compare. A reference that cannot be made is a finding
    that holds a second person back (unknown is never "the same"); an
    outage is raised. With no space *role* on the server (as the catalog's
    reading found) nothing is made: :data:`REFERENCE_NO_ROLE`."""
    from kazma_core.db import reference_schema
    from kazma_core.errors import described_error

    vectors = vector_table if vector_table and vector_table in present else None
    template, script = reference_schema.VECTOR_TEMPLATE, reference_schema.VECTOR_TEMPLATE_SCRIPT
    if not role:
        # The role is the server's, not a database's: the reference's apply
        # could not put the rules in place beside it either (and a check
        # makes no role). Until 2026-12-05 that was "could not be made",
        # internal_error, under a ref the command line showed nowhere.
        return [Finding(REFERENCE_SUBJECT, "Kazma's own schema cannot be made beside this database to compare its "
                        f"tables with: the role {SPACE_ROLE} does not exist on this server, and Kazma's rules are "
                        "put in place there with it", "run deploy/postgres/kazma_app_role.sql as the superuser "
                        "(kazma setup postgres does); then reload Kazma when it is idle", reason=REFERENCE_NO_ROLE)]
    try:
        shapes = _reference_shapes(url, all_rules, vectors, _vector_dimension(cur, vectors))
    except reference_schema.CreateDatabaseRefused:
        return [Finding(REFERENCE_SUBJECT, "Kazma's own schema cannot be made beside this database to compare its "
                        "tables with: Kazma's login may not create a database (it has no CREATEDB)",
                        "give the login CREATEDB: kazma setup postgres runs deploy/postgres/kazma_app_role.sql, "
                        "which gives it; then reload Kazma when it is idle", reason=REFERENCE_NO_CREATEDB)]
    except reference_schema.VectorExtensionRefused:
        return [Finding(REFERENCE_SUBJECT, f"pgvector's table cannot be made beside this database to "
                        f"compare it with: Kazma's login may not make pgvector's extension (only a superuser "
                        f"does), and the server has no {template}",
                        f"as the superuser, run {script} once on this server", reason=REFERENCE_NO_TEMPLATE)]
    except reference_schema.VectorTemplateRefused as exc:
        # The template's own catalog names (a superuser made them), or its
        # owner's: never a row's text, said whole, so the owner sees what
        # to take out.
        return [Finding(REFERENCE_SUBJECT, f"{template} {exc.what} ({'; '.join(exc.strangers[:12])}): the "
                        "reference is not made from it",
                        f"as the superuser, drop it (ALTER DATABASE {template} IS_TEMPLATE false; DROP DATABASE "
                        f"{template}) and run {script} again", reason=REFERENCE_TEMPLATE)]
    except _reference_errors() as exc:
        return [Finding(REFERENCE_SUBJECT, str(described_error(
            "Kazma's own schema could not be made beside this database to compare its tables with", exc)),
            "what failed is logged under the ref above: in kazma.log when Kazma made it, on the console "
            "when scripts/row_security.py did; the next look makes it again",
            reason=REFERENCE_FAILED)]
    out: list[Finding] = []
    for table in present:
        real = _shape(cur, table)
        if real is None:
            continue
        more, notes = _shape_differences(table, real, shapes.get(table))
        if more:
            out.append(Finding(table, f"differs from what Kazma makes: {'; '.join(more)}",
                               "drop what is not Kazma's, or make it again as Kazma's, as the owner",
                               kind=FINDING_DIFFERS))
        if notes:
            out.append(_lacks_finding(table, notes))
        foreign = _rows(cur, "SELECT a.attname::text FROM pg_catalog.pg_attribute a WHERE a.attrelid = "
                             "pg_catalog.to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped "
                             "AND a.attcollation >= %s ORDER BY 1", (_quoted(table), _FIRST_USER_OID))
        if foreign:
            out.append(Finding(table, f"columns with a collation that is not Postgres' own: "
                                      f"{', '.join(r[0] for r in foreign)}", "ALTER the column back as the owner"))
    return out


def _own_function_findings(cur: Any) -> list[Finding]:
    """Kazma's two functions a space's statement runs (:data:`_OWN_IMPLICIT`)
    as ``KAZMA_PG_FUNCTIONS`` writes them: in ``public``, PL/pgSQL, its body,
    SECURITY INVOKER, no setting of its own, owned by the tables' owner. The
    policy function's own state is :func:`_function_state`'s; the audit
    guard's is read here (absent before the documents' store made it)."""
    guard = "kazma_document_audit_guard"
    found = _rows(cur, "SELECT l.lanname::text AS lang, p.prosrc, p.prosecdef, p.proconfig IS NULL AS unset, "
                       "pg_catalog.pg_get_userbyid(p.proowner) AS owner FROM pg_catalog.pg_proc p "
                       "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
                       "WHERE p.oid = pg_catalog.to_regprocedure(%s)", (f"public.{guard}()",))
    if not found:
        return []
    lang, src, definer, unset, owner = found[0]
    tables = _one(cur, "SELECT pg_catalog.pg_get_userbyid(relowner) FROM pg_catalog.pg_class "
                       "WHERE oid = pg_catalog.to_regclass('public.document_audit_events')")
    if (lang == "plpgsql" and str(src or "").strip() == _dollar_body(KAZMA_PG_FUNCTIONS[guard]) and not definer
            and unset and (tables is None or owner == tables)):
        return []
    return [Finding(f"public.{guard}()", "the audit guard is not Kazma's (its language, body, invoker, settings or "
                                         "owner)", _APPLY)]


def _flags(cur: Any, table: str) -> tuple[bool, bool]:
    row = _rows(cur, "SELECT relrowsecurity, relforcerowsecurity FROM pg_catalog.pg_class WHERE oid = pg_catalog.to_regclass(%s)",
                (_quoted(table),))
    return (bool(row[0][0]), bool(row[0][1])) if row else (False, False)


def _has_column(cur: Any, table: str, column: str) -> bool:
    return bool(_one(cur, "SELECT count(*) FROM pg_catalog.pg_attribute WHERE attrelid = pg_catalog.to_regclass(%s) AND attname = %s "
                          "AND attnum > 0 AND NOT attisdropped", (_quoted(table), column)))


def _owned_sequences(cur: Any, table: str) -> list[str]:
    return [r[0] for r in _rows(
        cur, "SELECT s.oid::regclass::text FROM pg_catalog.pg_class s JOIN pg_catalog.pg_depend d ON d.objid = s.oid "
             "AND d.classid = 'pg_catalog.pg_class'::regclass AND d.deptype IN ('a', 'i') "
             "WHERE s.relkind = 'S' AND d.refobjid = pg_catalog.to_regclass(%s) ORDER BY 1", (_quoted(table),))]


def _table_findings(cur: Any, table: str, rule: Rule, role: bool) -> list[Finding]:
    out: list[Finding] = []
    enabled, forced = _flags(cur, table)
    policies = _policies(cur, table)
    if rule.kind == _SPACE:
        if rule.column and not _has_column(cur, table, rule.column):
            out.append(Finding(table, f"no {rule.column} column", _APPLY))
        if not enabled:
            out.append(Finding(table, "row security is off", _APPLY))
        ours = [p for p in policies if p[0] == POLICY]
        if not ours:
            out.append(Finding(table, "Kazma's policy is missing", _APPLY))
        elif not _policy_is_the_rules(cur, table, rule, ours[0]):
            beyond = _beyond_the_rule(cur, table)
            out.append(Finding(table, "Kazma's policy is not the rule's (command, roles or text"
                                      + (f"; it depends on {', '.join(beyond)}" if beyond else "") + ")", _APPLY))
    elif enabled:
        out.append(Finding(table, "row security is on for a table with no policy rule", _APPLY))
    if forced:
        out.append(Finding(table, "row security is forced: dumps fail and the owner sees nothing",
                           "ALTER TABLE ... NO FORCE ROW LEVEL SECURITY as the owner"))
    opening, other = _opening_policies(cur, table)
    if opening:
        out.append(Finding(table, f"policies that are not Kazma's: {', '.join(opening)}",
                           "DROP POLICY as the owner: a second permissive policy widens what a space sees"))
    if other:
        # Restrictive or for other roles: they widen nothing, yet a policy's
        # expression runs with a space's statement (the fourth review).
        out.append(Finding(table, f"policies that are not Kazma's (restrictive, or for other roles; their "
                                  f"expressions run with a space's statements): {', '.join(other)}",
                           "DROP POLICY as the owner"))
    rewrites = _rewrite_rules(cur, table)
    if rewrites:
        out.append(Finding(table, f"rewrite rules, whose actions run as the table's owner past every policy: "
                                  f"{', '.join(rewrites)}", "DROP RULE as the owner"))
    if role:
        columns = [f"{c} (PUBLIC)" for c in _column_rights(cur, table, public=True)]
        columns += [f"{c} ({SPACE_ROLE})" for c in _column_rights(cur, table, public=False)]
        if columns:
            out.append(Finding(table, f"rights on single columns, which the rules never grant: {', '.join(columns)}",
                               "python scripts/row_security.py apply; PUBLIC's are revoked by the owner"))
    if role:
        held = _table_rights(cur, table)
        want = set(rule.rights)
        if held != want:
            out.append(Finding(table, f"the space role may {', '.join(sorted(held)) or 'do nothing'}; the rule "
                                      f"says {', '.join(sorted(want)) or 'nothing'}",
                               "python scripts/row_security.py apply; a PUBLIC grant is revoked by the owner"))
        if "INSERT" in want:
            for seq in _owned_sequences(cur, table):
                if not _one(cur, "SELECT pg_catalog.has_sequence_privilege(%s, %s, 'USAGE')", (SPACE_ROLE, seq)):
                    out.append(Finding(seq, "the space role may not use the sequence of its inserts",
                                       _APPLY))
    return out


def _schema_findings(cur: Any, all_rules: dict[str, Rule], role: bool) -> list[Finding]:
    out: list[Finding] = []
    if role:
        if not _one(cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'USAGE')", (SPACE_ROLE,)):
            out.append(Finding("schema public", "the space role may not use the schema", _APPLY))
        if _one(cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'CREATE')", (SPACE_ROLE,)):
            out.append(Finding("schema public", "the space role may create in the schema (review L3)",
                               "REVOKE CREATE ON SCHEMA public FROM PUBLIC as the owner"))
        defaults = _rows(cur, "SELECT pg_get_userbyid(d.defaclrole) FROM pg_catalog.pg_default_acl d, aclexplode(d.defaclacl) a "
                              "WHERE a.grantee IN (0, (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)) "
                              "AND d.defaclobjtype = 'r'", (SPACE_ROLE,))
        if defaults:
            out.append(Finding("default privileges", "tables made later would be open to the space role "
                                                     f"(set by {', '.join(sorted({d[0] for d in defaults}))})",
                               "ALTER DEFAULT PRIVILEGES ... REVOKE as that role"))
        out += _other_schema_findings(cur)
    # An extension's view or table counts too: a superuser can add any
    # object to an extension, and membership says nothing of what it shows.
    tables = _rows(cur, "SELECT c.relname, c.relkind, EXISTS (SELECT 1 FROM pg_catalog.pg_depend d WHERE d.objid = c.oid "
                        "AND d.deptype = 'e') AS packaged FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
                        "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                        "ORDER BY 1")
    for name, kind, packaged in tables:
        if kind in ("v", "m"):
            if packaged and not (role and _table_rights(cur, name)):
                continue  # an extension's own view the space role cannot read
            out.append(Finding(name, "a view runs as its owner and shows every space's rows"
                                     + (" (an extension's, open to the space role)" if packaged else ""),
                               "drop it, or move it out of Kazma's database"))
        elif name not in all_rules:
            held = _table_rights(cur, name) if role else set()
            out.append(Finding(name, "a table with no rule" + (f", open to the space role: {sorted(held)}"
                                                                if held else " (the space role may not read it)"),
                               "give it a rule in db/row_security.RULES" if held else "",
                               blocking=bool(held)))
    definers = _rows(cur, "SELECT p.oid::regprocedure::text FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
                          "WHERE n.nspname = 'public' AND p.prosecdef AND NOT EXISTS "
                          "(SELECT 1 FROM pg_catalog.pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') ORDER BY 1")
    if role:
        # Any schema, an extension's too: a column's default, a check or a
        # policy calls a function by its OID, past its schema's USAGE, and
        # runs it as its owner when it is SECURITY DEFINER.
        definers += _rows(cur, "SELECT p.oid::regprocedure::text FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n "
                               "ON n.oid = p.pronamespace WHERE p.prosecdef AND n.nspname NOT IN "
                               "('pg_catalog', 'information_schema') "
                               "AND pg_catalog.has_function_privilege(%s, p.oid, 'EXECUTE') ORDER BY 1", (SPACE_ROLE,))
    for name in sorted({row[0] for row in definers}):
        out.append(Finding(name, "a SECURITY DEFINER function runs as its owner and can show every space's rows",
                           "drop it, or make it SECURITY INVOKER"))
    for (name,) in _rows(cur, "SELECT n.nspname::text || '.' || c.relname::text FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
                              "ON n.oid = c.relnamespace WHERE n.nspname IN ('pg_catalog', 'information_schema') "
                              "AND c.relname = ANY(%s::text[]) ORDER BY 1", (sorted(all_rules),)):
        out.append(Finding(name, "a relation named like a table of the rules in Postgres' own schemas: Postgres' "
                                 "catalog is searched before public, so a statement naming the table finds it first",
                           "only a superuser makes one there: drop it as a superuser"))
    trusted = {"pg_cast": _trusted_members(cur, "pg_cast"), "pg_opclass": _trusted_members(cur, "pg_opclass"),
               "pg_proc": _trusted_members(cur, "pg_proc"), "pg_operator": _trusted_members(cur, "pg_operator")}
    for oid, name in _rows(cur, "SELECT c.oid::int8, pg_catalog.format('%%s AS %%s', "
                                "pg_catalog.format_type(castsource, NULL), pg_catalog.format_type(casttarget, NULL)) "
                                "FROM pg_catalog.pg_cast c WHERE c.oid >= %s ORDER BY 2", (_FIRST_USER_OID,)):
        if int(oid) not in trusted["pg_cast"]:
            out.append(Finding(f"a cast {name}", "a cast that no named extension made: Postgres runs it implicitly "
                                                 "with a statement on a column of its type", "DROP it as its owner"))
    for oid, name in _rows(cur, "SELECT oid::int8, opcname::text FROM pg_catalog.pg_opclass WHERE oid >= %s "
                                "ORDER BY 2", (_FIRST_USER_OID,)):
        if int(oid) not in trusted["pg_opclass"]:
            out.append(Finding(f"an operator class {name}", "an operator class that no named extension made: an "
                                                            "index's class runs with a space's statements",
                               "DROP it as its owner"))
    # Kazma's statements name Postgres' own functions and operators without a
    # schema, on a path of public: one in public with a closer match for the
    # types a statement passes answers it instead (the fifth review).
    own = {int(r[0]) for r in _rows(cur, "SELECT pg_catalog.to_regprocedure(%s)::oid::int8 UNION "
                                         "SELECT pg_catalog.to_regprocedure(%s)::oid::int8",
                                    (f"public.{SPACE_FUNCTION}()", "public.kazma_document_audit_guard()"))
           if r[0] is not None}
    for oid, name in _rows(cur, "SELECT p.oid::int8, 'public.' || p.proname || '(' || "
                                "pg_catalog.pg_get_function_identity_arguments(p.oid) || ')' FROM pg_catalog.pg_proc p "
                                "WHERE p.pronamespace = 'public'::pg_catalog.regnamespace ORDER BY 2"):
        if int(oid) not in own and int(oid) not in trusted["pg_proc"]:
            out.append(Finding(name, "a function in public that is neither Kazma's nor a named extension's: one "
                                     "that matches the types a statement passes more closely than Postgres' own "
                                     "answers Kazma's statements in its place",
                               "drop it, or move it out of public, as its owner"))
    for oid, name in _rows(cur, "SELECT o.oid::int8, pg_catalog.format('public.%%s(%%s, %%s)', o.oprname, "
                                "pg_catalog.format_type(o.oprleft, NULL), pg_catalog.format_type(o.oprright, NULL)) "
                                "FROM pg_catalog.pg_operator o WHERE o.oprnamespace = "
                                "pg_catalog.to_regnamespace(%s) ORDER BY 2", ("public",)):
        if int(oid) not in trusted["pg_operator"]:
            out.append(Finding(name, "an operator in public that is not a named extension's: one that matches the "
                                     "types a statement passes more closely answers it in Postgres' own's place",
                               "drop it, or move it out of public, as its owner"))
    for (name,) in _rows(cur, "SELECT pubname::text FROM pg_catalog.pg_publication WHERE puballtables UNION "
                              "SELECT p.pubname::text FROM pg_catalog.pg_publication_namespace n "
                              "JOIN pg_catalog.pg_publication p ON p.oid = n.pnpubid "
                              "WHERE n.pnnspid = 'public'::pg_catalog.regnamespace ORDER BY 1"):
        out.append(Finding(f"publication {name}", "a publication of every table, or of the schema public: it sends "
                                                  "every space's rows elsewhere", "DROP PUBLICATION as its owner"))
    for (name,) in _rows(cur, "SELECT c.relname::text FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
                              "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND EXISTS (SELECT 1 FROM "
                              "pg_catalog.pg_class k WHERE k.relnamespace = 'pg_catalog'::pg_catalog.regnamespace "
                              "AND k.relname = c.relname) ORDER BY 1"):
        out.append(Finding(f"public.{name}", "a relation named like one of Postgres' own catalog: a reader whose "
                                             "path names public before pg_catalog would read it instead",
                           "drop it, or name it otherwise"))
    for name, event in _rows(cur, "SELECT evtname::text, evtevent::text FROM pg_catalog.pg_event_trigger "
                                  "WHERE evtenabled <> 'D' ORDER BY 1"):
        out.append(Finding(f"event trigger {name}", f"an event trigger ({event}) runs a superuser's code in Kazma's "
                                                    "database; one at a sign-in can change what a space connection's "
                                                    "start set",
                           "DROP EVENT TRIGGER, or ALTER EVENT TRIGGER ... DISABLE, as a superuser"))
    return out


def _other_schema_findings(cur: Any) -> list[Finding]:
    """What the space role may reach in a schema other than ``public`` (S4-01
    step 6 review): a view or a table there it may read or change -- a view
    runs as its owner, a table has no rule. Its connection resolves names
    in ``public`` alone (:data:`PINNED_OPTIONS`), so Kazma's statements
    never name them; a function a column's default calls could."""
    out: list[Finding] = []
    for schema, name, kind in _rows(
            cur, "SELECT n.nspname::text AS schema, c.relname::text AS name, c.relkind::text AS kind "
                 "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                 "WHERE n.nspname NOT IN ('public', 'pg_catalog', 'information_schema') "
                 "AND n.nspname NOT LIKE 'pg\\_%%' AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                 "AND pg_catalog.has_schema_privilege(%s, n.oid, 'USAGE') "
                 "AND (pg_catalog.has_table_privilege(%s, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE') "
                 "OR pg_catalog.has_any_column_privilege(%s, c.oid, 'SELECT, INSERT, UPDATE')) ORDER BY 1, 2",
            (SPACE_ROLE, SPACE_ROLE, SPACE_ROLE)):
        what = "a view, which runs as its owner" if kind in ("v", "m") else "a table with no rule"
        out.append(Finding(f"{schema}.{name}", f"{what}, in a schema the space role may use, open to it",
                           f"REVOKE the space role's rights on it, or its use of the schema {schema}, as their "
                           "owner"))
    return out


def _findings(cur: Any, all_rules: dict[str, Rule], url: str = "", vector_table: str | None = None, *,
              reference: bool = False) -> list[Finding]:
    out = _role_findings(cur)
    role = _role_row(cur) is not None
    out += _function_findings(cur) + _own_function_findings(cur) + _public_findings(cur)
    present = _present(cur, all_rules)
    for table in present:
        out += _table_findings(cur, table, all_rules[table], role)
    if reference and url:
        out += _reference_findings(cur, url, all_rules, present, vector_table, role=role)
    return out + _schema_findings(cur, all_rules, role)


def check(url: str, *, vector_table: str | None = None, reference: bool = False) -> list[Finding]:
    """How the database at *url* differs from the rules: empty when every
    table there holds its rule. A table not made yet is skipped.

    Read-only by default: the catalog read on the owner's connection,
    nothing written or made anywhere. *reference* also compares each rule's
    table with what Kazma makes (:func:`_reference_findings`), which makes a
    scratch database on the server, runs Kazma's makers and ``apply``
    there, and drops it (once a process): only the arming proof, the armed
    look, the armed precondition and the owner's ``scripts/row_security.py
    check`` ask for it -- never a path that runs with the lock not armed
    (``tests/test_reference_schema.py`` holds every caller to that)."""
    table = vector_table if vector_table is not None else _configured_vector_table()
    all_rules = rules(table)
    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        return _findings(cur, all_rules, url, table or None, reference=reference)


def role_findings(url: str) -> list[Finding]:
    """What the space role lacks in the catalog of the database at *url*,
    read-only on the owner's connection: the precondition's words while the
    lock is not armed (``second_lock._role_words``)."""
    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        return _role_findings(cur)


# ── putting the rules in place ──────────────────────────────────────────


@dataclass
class Applied:
    """What :func:`apply` did."""

    changed: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    refused: str = ""
    #: What still keeps the lock from holding after the pass (the role, its
    #: membership, the function): said, never "complete" (step 2 review M2).
    unresolved: list[str] = field(default_factory=list)
    #: Checkpoint rows given their thread's space by the backfill (step 4).
    backfilled: int = 0
    #: What the pass did not do and why, without keeping the lock from
    #: holding (a backfill on a database that is not this install's own).
    notes: list[str] = field(default_factory=list)
    #: Why no checkpoint row's space was backfilled, when none was (a
    #: database that is not this install's own). The rules hold without it,
    #: but armed on it those threads' old state stays the owner's: the script
    #: says it loudly (step 4 delta review N3).
    not_backfilled: str = ""

    @property
    def complete(self) -> bool:
        return not self.refused and not self.left and not self.unresolved


_in_place = False


def in_place() -> bool:
    """True once :func:`apply` has put the rules in place in this process:
    from then on a table Kazma makes gets its rule as it is made."""
    return _in_place


def _mark_in_place(value: bool = True) -> None:
    global _in_place
    _in_place = value


def _who(cur: Any) -> tuple[str, bool, bool]:
    row = _rows(cur, "SELECT session_user::text, rolsuper, rolcreaterole FROM pg_catalog.pg_roles WHERE rolname = session_user")[0]
    return str(row[0]), bool(row[1]), bool(row[2])


def _not_the_owner(cur: Any, login: str, tables: list[str]) -> list[str]:
    return [t for t in tables
            if _one(cur, "SELECT pg_get_userbyid(relowner) FROM pg_catalog.pg_class WHERE oid = pg_catalog.to_regclass(%s)",
                    (_quoted(t),)) != login]


def _make_role(cur: Any, version: int) -> list[str]:
    """The role, when the login may make roles (a compose install that signs
    in as the superuser; otherwise the role file makes it), and Kazma's
    login's membership as it must be (:func:`_membership`), granted
    explicitly. A grant the login may not make is left for the role file and
    said in the result, never raised (step 2 review M2, L5)."""
    import psycopg

    done: list[str] = []
    if _role_row(cur) is None:
        cur.execute(f"CREATE ROLE {SPACE_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                    "NOBYPASSRLS NOINHERIT")
        done.append(f"made the role {SPACE_ROLE}")
    role = _role_row(cur)
    state = _membership(cur, role[0]) if role is not None else ""
    if role is None or state not in ("is not a member of the role with SET", "is not a member of the role"):
        return done  # held as it must be, or with INHERIT, which only the role file mends
    grant = (f"GRANT {SPACE_ROLE} TO SESSION_USER WITH INHERIT FALSE, SET TRUE" if version >= 160000
             else f"GRANT {SPACE_ROLE} TO SESSION_USER")
    try:
        with cur.connection.transaction():
            cur.execute(grant)
        done.append(f"made Kazma's login a member of {SPACE_ROLE}")
    except psycopg.errors.InsufficientPrivilege:
        logger.warning("[row_security] Kazma's login may not grant itself %s: the role file does", SPACE_ROLE)
    return done


def _make_function(cur: Any) -> list[str]:
    """The policies' function, as Kazma's (made again when it is not), which
    the space role may run; PUBLIC may run none of Kazma's functions: a
    reader of Kazma's database that may run no function stays one (step 2
    review L3)."""
    done: list[str] = []
    if _function_state(cur):  # missing, or not Kazma's: made again (a right alone is only granted)
        cur.execute(KAZMA_PG_FUNCTIONS[SPACE_FUNCTION])
        done.append(f"made {SPACE_FUNCTION}()")
    name = f"public.{SPACE_FUNCTION}()"
    # PUBLIC's first: while PUBLIC may run it, so may the role, and its own
    # grant would look done (a whole copy restores it with PUBLIC's default).
    for public in _public_functions(cur):
        cur.execute(f"REVOKE EXECUTE ON FUNCTION {public} FROM PUBLIC")
        if not _public_may_run(cur, public):  # another role's function only warns: check's note says it
            done.append(f"PUBLIC may no longer run {public}")
    if not _one(cur, "SELECT pg_catalog.has_function_privilege(%s, %s, 'EXECUTE')", (SPACE_ROLE, name)):
        cur.execute(f"GRANT EXECUTE ON FUNCTION {name} TO {SPACE_ROLE}")
        done.append(f"{SPACE_ROLE} may run {name}")
    return done + _make_guard(cur)


def _make_guard(cur: Any) -> list[str]:
    """The audit guard (the documents' trigger function, run with a space's
    statements), made again as Kazma's when it is there and not: its body,
    SECURITY INVOKER, no setting of its own. Only when this login owns it:
    another role's stays a finding of ``check``."""
    guard = "kazma_document_audit_guard"
    found = _rows(cur, "SELECT p.prosrc, p.prosecdef, p.proconfig IS NULL AS unset, "
                       "pg_catalog.pg_get_userbyid(p.proowner) = session_user AS ours, l.lanname::text AS lang "
                       "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
                       "WHERE p.oid = pg_catalog.to_regprocedure(%s)", (f"public.{guard}()",))
    if not found:
        return []
    src, definer, unset, ours, lang = found[0]
    if not ours or (lang == "plpgsql" and str(src or "").strip() == _dollar_body(KAZMA_PG_FUNCTIONS[guard])
                    and not definer and unset):
        return []
    # Its DDL names no schema: written for ``public`` here, so the path of the
    # rest of the transaction is not changed for it.
    cur.execute(KAZMA_PG_FUNCTIONS[guard].replace(f"FUNCTION {guard}()", f"FUNCTION public.{guard}()"))
    return [f"made {guard}() again"]


def _public_may_run(cur: Any, name: str) -> bool:
    return bool(_one(cur, "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p, aclexplode(coalesce(p.proacl, "
                          "acldefault('f', p.proowner))) a WHERE p.oid = pg_catalog.to_regprocedure(%s) AND a.grantee = 0)",
                     (name,)))


@contextmanager
def _table_transaction(conn: Any, lock_timeout_ms: int) -> Iterator[Any]:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'")
        cur.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0::bigint))", (SCHEMA_LOCK_KEY,))
        yield cur


#: The checkpoints' space column's default, as Kazma writes it (on the
#: pinned path, so its ``=`` is Postgres' own) and as Postgres prints it.
_SPACE_DEFAULT_SQL = f"NULLIF(pg_catalog.current_setting('{SPACE_SETTING}', true), '')"
_SPACE_DEFAULT_PRINTED = f"NULLIF(current_setting('{SPACE_SETTING}'::text, true), ''::text)"


def _space_default_is_kazmas(cur: Any, table: str, column: str) -> bool:
    """The space column's default is Kazma's: its text as printed, and no
    catalog edge but its own column (an operator or a function of another
    schema would be one: S4-01 step 6, the sixth review)."""
    found = _rows(cur, "SELECT pg_catalog.pg_get_expr(d.adbin, d.adrelid) AS text, d.oid::int8 AS id "
                       "FROM pg_catalog.pg_attrdef d JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid "
                       "AND a.attnum = d.adnum WHERE d.adrelid = pg_catalog.to_regclass(%s) AND a.attname = %s",
                  (_quoted(table), column))
    if not found:
        return False
    text, oid = found[0]
    edges = [e for e in _edges(cur, "pg_attrdef", oid) if e[0] != "table column"]
    return text == _SPACE_DEFAULT_PRINTED and not edges


def _apply_table(cur: Any, table: str, rule: Rule) -> list[str]:
    """One table's rule, inside the caller's transaction. Only what is
    missing, read with the catalog path pinned for the block whatever the
    caller's cursor has (its policy is compared exactly as printed there)."""
    with _pinned_path(cur):
        return _apply_table_pinned(cur, table, rule)


def _apply_table_pinned(cur: Any, table: str, rule: Rule) -> list[str]:
    done: list[str] = []
    q = _quoted(table)
    enabled, forced = _flags(cur, table)
    if rule.kind == _SPACE:
        if rule.column and not _has_column(cur, table, rule.column):
            # The default is taken at ALTER time for every row already there,
            # so nothing may be set (design 2): those rows stay the owner's.
            if _one(cur, "SELECT coalesce(pg_catalog.current_setting(%s, true), '')", (SPACE_SETTING,)):
                raise RuntimeError(f"a space is set on this connection: {table}'s column is added with none")
            from kazma_core.db.pg_schema import ensure_schema

            # A rule's table names are Kazma's own (letters, digits, _).
            ensure_schema(cur, [f"ALTER TABLE public.{table} ADD COLUMN IF NOT EXISTS {rule.column} TEXT "
                                f"DEFAULT {_SPACE_DEFAULT_SQL}"])
            done.append(f"{table}: added {rule.column}")
        elif rule.column and not _space_default_is_kazmas(cur, table, rule.column):
            # Made again as Kazma's: a default that reaches an operator or a
            # function of another schema runs with a space's insert.
            cur.execute(f"ALTER TABLE {q} ALTER COLUMN {rule.column} SET DEFAULT {_SPACE_DEFAULT_SQL}")
            done.append(f"{table}: the default of {rule.column} made again")
        if not enabled:
            cur.execute(f"ALTER TABLE {q} ENABLE ROW LEVEL SECURITY")
            done.append(f"{table}: row security on")
        ours = [p for p in _policies(cur, table) if p[0] == POLICY]
        if not ours or not _policy_is_the_rules(cur, table, rule, ours[0]):
            if ours:
                cur.execute(f"DROP POLICY {POLICY} ON {q}")
            cur.execute(_policy_sql(table, rule))
            done.append(f"{table}: policy {'made again' if ours else 'made'}")
    elif enabled:
        cur.execute(f"ALTER TABLE {q} DISABLE ROW LEVEL SECURITY")
        done.append(f"{table}: row security off (no policy rule)")
    if forced:
        cur.execute(f"ALTER TABLE {q} NO FORCE ROW LEVEL SECURITY")
        done.append(f"{table}: row security no longer forced")
    if _direct_rights(cur, table) != set(rule.rights) or _column_rights(cur, table, public=False):
        # A table's REVOKE takes its columns' grants with it.
        cur.execute(f"REVOKE ALL ON {q} FROM {SPACE_ROLE}")
        if rule.rights:
            cur.execute(f"GRANT {', '.join(rule.rights)} ON {q} TO {SPACE_ROLE}")
        done.append(f"{table}: the space role may {', '.join(rule.rights) or 'nothing'}")
    if "INSERT" in rule.rights:
        for seq in _owned_sequences(cur, table):
            if not _one(cur, "SELECT pg_catalog.has_sequence_privilege(%s, %s, 'USAGE')", (SPACE_ROLE, seq)):
                cur.execute(f"GRANT USAGE ON SEQUENCE {seq} TO {SPACE_ROLE}")
                done.append(f"{seq}: the space role may use it")
    return done


def _grant_schema(cur: Any, login: str) -> list[str]:
    """The space role's use of the schema. A login that may not grant it (the
    schema is another role's) leaves it to that role, said in the result
    (step 2 review L5)."""
    import psycopg

    if _one(cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'USAGE')", (SPACE_ROLE,)):
        return []
    try:
        with cur.connection.transaction():
            cur.execute(f"GRANT USAGE ON SCHEMA public TO {SPACE_ROLE}")
    except psycopg.errors.InsufficientPrivilege:
        logger.warning("[row_security] %s may not let %s use the schema public: its owner does", login, SPACE_ROLE)
        return []
    return [f"{SPACE_ROLE} may use the schema"]


def _lock_wait(exc: BaseException) -> bool:
    return getattr(exc, "sqlstate", None) == "55P03"


def apply(url: str, *, tables: Iterable[str] | None = None, vector_table: str | None = None,
          lock_timeout_ms: int = 300, tries: int = 3, budget_s: float = 20.0, mark: bool = True) -> Applied:
    """Put the rules in place in the database at *url*, as its owner.

    Idempotent: only what is missing is sent. Refused (nothing changed) when
    the role is missing and the login may not make it, or when the login does
    not own Kazma's tables -- a superuser that owns nothing would put every
    space's rows out of reach of the install itself. Each table is its own
    transaction under the schema lock, waiting at most *lock_timeout_ms* for
    it (a dump's lock must not queue every reader behind ours: review M15),
    *tries* times, all within *budget_s*; a table not taken is in ``left``.
    """
    import psycopg

    all_rules = rules(vector_table if vector_table is not None else _configured_vector_table())
    wanted = [t for t in (tables if tables is not None else all_rules) if t in all_rules]
    result = Applied()
    deadline = time.monotonic() + budget_s
    with _owner_connect(url) as conn:
        with conn.transaction(), conn.cursor() as cur:
            login, superuser, createrole = _who(cur)
            present = _present(cur, wanted)
            strangers = _not_the_owner(cur, login, present)
            if strangers:
                result.refused = (f"{login} does not own {', '.join(strangers)}: only the tables' owner puts the "
                                  "rules in place")
            elif _role_row(cur) is None and not (superuser or createrole):
                result.refused = (f"the role {SPACE_ROLE} does not exist and {login} may not make it: run "
                                  "deploy/postgres/kazma_app_role.sql as the superuser")
            if result.refused:
                logger.warning("[row_security] the rules were not put in place: %s", result.refused)
                return result
            result.changed += _make_role(cur, _version(cur))
            try:
                with conn.transaction():
                    result.changed += _make_function(cur)
            except psycopg.errors.InsufficientPrivilege:
                result.refused = (f"{SPACE_FUNCTION}() belongs to another role: its owner, or the superuser, "
                                  "drops it, and the next pass makes it Kazma's")
                logger.warning("[row_security] the rules were not put in place: %s", result.refused)
                return result
            result.changed += _grant_schema(cur, login)
            result.unresolved = [f"{f.subject}: {f.problem}" for f in _role_findings(cur) + _function_findings(cur)
                                 if f.blocking]
            if not _one(cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'USAGE')", (SPACE_ROLE,)):
                result.unresolved.append("schema public: the space role may not use the schema")
        for table in present:
            if not _take(conn, table, all_rules[table], result, lock_timeout_ms, tries, deadline):
                result.left.append(table)
        stamped = [t for t in present if all_rules[t].column == SPACE_COLUMN and t not in result.left]
        # A whole pass only (step 4 review L6): a table made later (the
        # checkpointer's setup, at every open) gets its rule, not a backfill.
        if stamped and tables is None:
            _backfill(url, conn, stamped, result, lock_timeout_ms, tries, deadline)
    if mark:  # the reference's scratch database is not this process's
        _mark_in_place()
    if result.left:
        logger.warning("[row_security] %d table(s) could not be taken in time and keep no rule until the next "
                       "pass: %s", len(result.left), ", ".join(result.left))
    if result.changed:
        logger.info("[row_security] rules put in place: %d change(s)", len(result.changed))
    return result


def _take(conn: Any, table: str, rule: Rule, result: Applied, lock_timeout_ms: int, tries: int,
          deadline: float) -> bool:
    """One table's rule in its own transaction; False when its lock was not
    had within the tries and the pass's budget."""
    import psycopg

    for attempt in range(max(1, tries)):
        if time.monotonic() >= deadline:
            return False
        try:
            with _table_transaction(conn, lock_timeout_ms) as cur:
                result.changed += _apply_table(cur, table, rule)
            return True
        except psycopg.Error as exc:
            if not _lock_wait(exc):
                raise
            time.sleep(min(0.2 * (attempt + 1), max(0.0, deadline - time.monotonic())))
    return False


# ── what opens a space's rows beyond the rules (S4-01 step 6 review H1) ───


@dataclass
class Removed:
    """What :func:`remove_opening` took away, what it could not, and what it
    found and kept because it opens nothing."""

    removed: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)


#: The space role's attributes that let it past every policy.
_PAST_THE_POLICIES = ("superuser", "bypassrls")


def _public_rights(cur: Any, table: str) -> set[str]:
    """The rights PUBLIC holds on *table* (every role, the space role too):
    on the whole table, and on any of its columns (``column: PRIVILEGE``)."""
    whole = {r[0] for r in _rows(
        cur, "SELECT a.privilege_type FROM pg_catalog.pg_class c, aclexplode(c.relacl) a "
             "WHERE c.oid = pg_catalog.to_regclass(%s) AND a.grantee = 0", (_quoted(table),))}
    return whole | set(_column_rights(cur, table, public=True))


def _space_role_grants_elsewhere(cur: Any, all_rules: dict[str, Rule]) -> list[tuple[str, str, str]]:
    """What the space role was granted itself beyond the rules, as (kind,
    schema, name): a relation that is not a rule's table, in any schema, and
    the use of a schema other than ``public``. Kazma grants it neither (a
    sequence's use, which ``apply`` grants for a rule's inserts, opens no
    row and is not read)."""
    if _role_row(cur) is None:
        return []
    rules_tables = sorted(all_rules)
    relations = _rows(
        cur, "SELECT 'relation' AS kind, n.nspname::text AS schema, c.relname::text AS name "
             "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
             "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
             "AND NOT (n.nspname = 'public' AND c.relname = ANY(%s::text[])) "
             "AND (EXISTS (SELECT 1 FROM aclexplode(c.relacl) a WHERE a.grantee = "
             "(SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)) "
             "OR EXISTS (SELECT 1 FROM pg_catalog.pg_attribute t, aclexplode(t.attacl) a WHERE t.attrelid = c.oid "
             "AND t.attacl IS NOT NULL AND a.grantee = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s))) "
             "ORDER BY 2, 3", (rules_tables, SPACE_ROLE, SPACE_ROLE))
    schemas = _rows(
        cur, "SELECT 'schema' AS kind, n.nspname::text AS schema, '' AS name FROM pg_catalog.pg_namespace n, "
             "aclexplode(n.nspacl) a WHERE n.nspname NOT IN ('public', 'pg_catalog', 'information_schema') "
             "AND a.grantee = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s) AND a.privilege_type = 'USAGE' "
             "ORDER BY 2", (SPACE_ROLE,))
    return [(str(k), str(s), str(n)) for k, s, n in relations + schemas]


def remove_opening(url: str, *, vector_table: str | None = None, lock_timeout_ms: int = 300) -> Removed:
    """Take away, as the tables' owner, what opens a space's rows beyond the
    rules and that Kazma can remove without losing anything of its own:

    * a PERMISSIVE policy on a table of the rules that is not Kazma's and
      applies to the space role (to PUBLIC, to it, or to a role it is a
      member of) -- a second permissive policy widens every space's
      reading; a RESTRICTIVE one, or one for other roles only, opens
      nothing and is kept (an operator's hardening), said in ``kept``;
    * the rights PUBLIC holds on such a table, on the whole table or on any
      of its columns;
    * what the space role was granted itself beyond the rules: a relation
      that is not a rule's table, in any schema, or the use of a schema
      other than ``public``;
    * PUBLIC's or the space role's CREATE on the schema, and SUPERUSER or
      BYPASSRLS on the space role.

    ``apply`` puts back only Kazma's own pieces, so a look that ran
    ``apply`` alone said "put back" over a planted ``USING (true)`` policy
    every 15 minutes (review H1).

    Each change is its own short transaction (a table's under the schema
    lock, waiting at most *lock_timeout_ms*) and is said at WARNING. What
    the login may not change, or a table not taken in time, is in ``left``.
    The rest that ``check`` names -- views, SECURITY DEFINER functions,
    rewrite rules, triggers, default privileges, the role's other attributes
    and memberships -- may be an operator's own: never dropped here, they
    stay findings. A driver error other than a refusal or a lock wait (an
    outage) is raised."""
    import psycopg
    from psycopg import sql

    def _refused(exc: BaseException) -> bool:
        return isinstance(exc, (psycopg.errors.InsufficientPrivilege, psycopg.errors.LockNotAvailable))

    all_rules = rules(vector_table if vector_table is not None else _configured_vector_table())
    out = Removed()
    with _owner_connect(url) as conn:
        with conn.transaction(), conn.cursor() as cur:
            present = _present(cur, all_rules)
        for table in present:
            done: list[str] = []  # said once its transaction is committed
            kept: list[str] = []
            name = sql.Identifier("public", table)
            try:
                with _table_transaction(conn, lock_timeout_ms) as cur:
                    opening, other = _opening_policies(cur, table)
                    for policy in opening:
                        cur.execute(sql.SQL("DROP POLICY {} ON {}").format(sql.Identifier(policy), name))
                        done.append(f"{table}: the policy {policy} (not Kazma's, and it widened a space's rows)")
                    kept += [f"{table}: the policy {policy} (not Kazma's; it opens nothing to a space)"
                             for policy in other]
                    public = _public_rights(cur, table)
                    if public:
                        # Not the owner, a REVOKE only warns: read again. A
                        # table's REVOKE takes its columns' grants with it.
                        cur.execute(sql.SQL("REVOKE ALL ON {} FROM PUBLIC").format(name))
                        if _public_rights(cur, table):
                            out.left.append(f"{table}: PUBLIC's rights (only the table's owner revokes them)")
                        else:
                            done.append(f"{table}: PUBLIC's rights ({', '.join(sorted(public))})")
            except psycopg.Error as exc:
                if not _refused(exc):
                    raise
                out.left.append(f"{table}: {type(exc).__name__}")
                continue
            out.removed += done
            out.kept += kept
        _take_away_grants(conn, all_rules, out, _refused)
        try:
            with conn.transaction(), conn.cursor() as cur:
                if _role_row(cur) is not None and _one(
                        cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'CREATE')", (SPACE_ROLE,)):
                    cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                    cur.execute(f"REVOKE CREATE ON SCHEMA public FROM {SPACE_ROLE}")
                    if _one(cur, "SELECT pg_catalog.has_schema_privilege(%s, 'public', 'CREATE')", (SPACE_ROLE,)):
                        out.left.append("schema public: CREATE for the space role (only the schema's owner "
                                        "revokes it)")
                    else:
                        out.removed.append("schema public: CREATE for PUBLIC and the space role")
        except psycopg.Error as exc:
            if not _refused(exc):
                raise
            out.left.append(f"schema public: CREATE ({type(exc).__name__})")
        try:
            done = []
            with conn.transaction(), conn.cursor() as cur:
                role = _role_row(cur)
                attrs = dict(zip(("superuser", "bypassrls"), (role[2], role[5]), strict=True)) if role else {}
                for attr in [a for a in _PAST_THE_POLICIES if attrs.get(a)]:
                    cur.execute(f"ALTER ROLE {SPACE_ROLE} NO{attr.upper()}")
                    done.append(f"{SPACE_ROLE}: {attr.upper()}")
            out.removed += done
        except psycopg.Error as exc:
            if not _refused(exc):
                raise
            out.left.append(f"{SPACE_ROLE}: SUPERUSER or BYPASSRLS ({type(exc).__name__}: only a superuser "
                            "changes it)")
    for line in out.removed:
        logger.warning("[row_security] removed as the owner, it opened a space's rows: %s", line)
    for line in out.left:
        logger.warning("[row_security] could not remove what opens a space's rows: %s", line)
    for line in out.kept:
        logger.info("[row_security] kept, it opens nothing to a space: %s", line)
    return out


def _take_away_grants(conn: Any, all_rules: dict[str, Rule], out: Removed, refused: Any) -> None:
    """The space role's own grants beyond the rules (:func:`_space_role_grants_elsewhere`),
    each revoked in its own transaction and read again: a REVOKE by a login
    that does not own the object only warns."""
    import psycopg
    from psycopg import sql

    with conn.transaction(), conn.cursor() as cur:
        found = _space_role_grants_elsewhere(cur, all_rules)
    role = sql.Identifier(SPACE_ROLE)
    for kind, schema, name in found:
        what = f"schema {schema}: its use" if kind == "schema" else f"{schema}.{name}: its rights"
        try:
            with conn.transaction(), conn.cursor() as cur:
                if kind == "schema":
                    cur.execute(sql.SQL("REVOKE USAGE ON SCHEMA {} FROM {}").format(sql.Identifier(schema), role))
                else:
                    cur.execute(sql.SQL("REVOKE ALL ON {} FROM {}").format(sql.Identifier(schema, name), role))
                still = any((k, s, n) == (kind, schema, name)
                            for k, s, n in _space_role_grants_elsewhere(cur, all_rules))
        except psycopg.Error as exc:
            if not refused(exc):
                raise
            out.left.append(f"{what} for {SPACE_ROLE} ({type(exc).__name__})")
            continue
        if still:
            out.left.append(f"{what} for {SPACE_ROLE} (only its owner revokes them)")
        else:
            out.removed.append(f"{what} for {SPACE_ROLE} (never one of the rules')")


# ── the checkpoints' backfill (S4-01 step 4, design 7.3) ────────────────

#: The longest a backfill statement may run (step 4 review L6): one that
#: would run longer is stopped, and its table is left for the next pass.
_BACKFILL_STATEMENT_MS = 15000
#: The temporary table the thread records are loaded into, once per pass.
_HOMES = "kazma_thread_homes"


def _backfill(url: str, conn: Any, tables: list[str], result: Applied, lock_timeout_ms: int, tries: int,
              deadline: float) -> None:
    """Every checkpoint row gets its thread's space: the record store's
    (``thread_scopes.db``) for a thread of another space, NULL for the
    owner's -- a thread with no record is from before Spaces (N19), and a
    wrong stamp (a thread moved to the owner) goes back. At every whole
    pass, not once: an older build run after a revert writes NULL for
    another space's thread.

    Only on this install's own database (step 4 review M2): the records are
    this install's, and on a replica or another database they would undo its
    stamps -- Spaces on replicas is not covered. The store is read
    read-only (M1): a missing one is said in ``unresolved``, never read as
    "no threads", and so is an empty one while rows carry a space's stamp;
    one that cannot be read the same. The lock is not to be armed on a half
    backfill. Set-based (L6): the records go once into a temporary table,
    then two statements per table, each its own transaction under the
    schema lock with a lock wait and a statement timeout; a table not
    finished is in ``left``."""
    import sqlite3

    from kazma_core.db.availability import kazma_database
    from kazma_core.spaces import threads
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    # The one answer (availability.kazma_database: by identity too; S4-01
    # step 5 review M1). Asked on its own connection: the apply's is left as
    # it was, outside a transaction (review L1).
    ours = kazma_database(url, by_identity=True)  # the operator's apply: by any name, armed or not
    if ours is None:
        # Not told: the servers' identities could not be read now. Not read
        # as "another database" -- said as what it is, so a run again is the
        # remedy, not --url-from.
        result.not_backfilled = ("checkpoints: whether this is the database this install's own address names "
                                 "could not be told now (a server's identity could not be read), so their spaces "
                                 "are not backfilled; run it again when both servers answer")
        logger.warning("[row_security] %s", result.not_backfilled)
        result.notes.append(result.not_backfilled)
        return
    if not ours:
        result.not_backfilled = ("checkpoints: not the database this install's own address names (compared by "
                                 "server and database), so their spaces are not backfilled from this install's "
                                 "thread records (Spaces on replicas is not covered)")
        result.notes.append(result.not_backfilled)
        return
    try:
        homes = threads.thread_spaces()
    except FileNotFoundError:
        result.unresolved.append("checkpoints: this install's thread records are not there: their spaces "
                                 "were not backfilled")
        logger.warning("[row_security] the checkpoints' backfill found no thread records: nothing was changed")
        return
    except (sqlite3.Error, OSError) as exc:
        result.unresolved.append(f"checkpoints: the threads' spaces could not be read ({type(exc).__name__})")
        logger.warning("[row_security] the checkpoints' backfill could not read the thread records: %s",
                       type(exc).__name__)
        return
    others = {t: s for t, s in homes.items() if s and s != OWNER_SPACE_ID}
    if not homes and _any_stamped(conn, tables):
        result.unresolved.append("checkpoints: this install's thread records list no thread, yet rows carry a "
                                 "space: their spaces were not backfilled")
        logger.warning("[row_security] the thread records are empty while checkpoints carry a space: the "
                       "backfill changed nothing")
        return
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(f"CREATE TEMP TABLE IF NOT EXISTS {_HOMES} (thread_id text PRIMARY KEY, "
                        "space_id text NOT NULL) ON COMMIT PRESERVE ROWS")
            cur.execute(f"TRUNCATE {_HOMES}")
            with cur.copy(f"COPY {_HOMES} (thread_id, space_id) FROM STDIN") as copy:
                for thread_id, space in others.items():
                    copy.write_row((thread_id, space))
        for table in tables:
            if not _backfill_table(conn, table, result, lock_timeout_ms, tries, deadline):
                result.left.append(f"{table} (its rows' spaces)")
    finally:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {_HOMES}")
    if result.backfilled:
        result.changed.append(f"checkpoints: {result.backfilled} row(s) given their thread's space")


def _any_stamped(conn: Any, tables: list[str]) -> bool:
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    with conn.transaction(), conn.cursor() as cur:
        return any(_one(cur, f"SELECT EXISTS (SELECT 1 FROM public.{t} WHERE {SPACE_COLUMN} IS NOT NULL "  # noqa: S608  # nosec B608 - a rule's table
                             f"AND {SPACE_COLUMN} <> %s)", (OWNER_SPACE_ID,)) for t in tables)


def _backfill_table(conn: Any, table: str, result: Applied, lock_timeout_ms: int, tries: int,
                    deadline: float) -> bool:
    """One table's two statements: each row of a recorded thread of another
    space gets that space, and a row stamped with a space whose thread is
    not one goes back to the owner (NULL). False when one did not finish."""
    import psycopg

    from kazma_core.spaces.scope import OWNER_SPACE_ID

    statements = (
        (f"UPDATE public.{table} AS c SET {SPACE_COLUMN} = h.space_id FROM {_HOMES} h "  # nosec B608 - a rule's table
         f"WHERE c.thread_id = h.thread_id AND c.{SPACE_COLUMN} IS DISTINCT FROM h.space_id", ()),
        (f"UPDATE public.{table} AS c SET {SPACE_COLUMN} = NULL "  # nosec B608 - a rule's table
         f"WHERE c.{SPACE_COLUMN} IS NOT NULL AND c.{SPACE_COLUMN} <> %s "
         f"AND NOT EXISTS (SELECT 1 FROM {_HOMES} h WHERE h.thread_id = c.thread_id)", (OWNER_SPACE_ID,)),
    )
    for statement, params in statements:
        for attempt in range(max(1, tries)):
            if time.monotonic() >= deadline:
                return False
            try:
                with _table_transaction(conn, lock_timeout_ms) as cur:
                    cur.execute(f"SET LOCAL statement_timeout = '{int(_BACKFILL_STATEMENT_MS)}ms'")
                    cur.execute(statement, params or None)
                    result.backfilled += max(0, cur.rowcount)
                break
            except psycopg.Error as exc:
                if getattr(exc, "sqlstate", None) == "57014":  # stopped at its timeout: left for the next pass
                    return False
                if not _lock_wait(exc):
                    raise
                time.sleep(min(0.2 * (attempt + 1), max(0.0, deadline - time.monotonic())))
        else:
            return False
    return True


# ── tables made later (review H3) ───────────────────────────────────────


#: Whether a database holds Kazma's rules, asked on a store's own cursor
#: before anything else is sent there: every relation, operator and
#: parameter's type written whole, so whatever its search path names (a
#: closer match in ``public`` included) this one read answers it.
_HOLDS_RULES_SQL = ("SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_policy WHERE polname OPERATOR(pg_catalog.=) "
                    "%s::pg_catalog.name) AND EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname "
                    "OPERATOR(pg_catalog.=) %s::pg_catalog.name)")


def _holds_rules(cur: Any) -> bool:
    """This database already holds Kazma's rules: a table made here joins
    them. Safe on any search path (:data:`_HOLDS_RULES_SQL`)."""
    return bool(_one(cur, _HOLDS_RULES_SQL, (POLICY, SPACE_ROLE)))


def apply_made_tables(cur: Any, made: Iterable[str], *, vector_table: str | None = None) -> list[str]:
    """The rule of each table just made, in the caller's transaction.

    Called by ``pg_schema.ensure_schema`` with the tables it made (and
    pgvector's name, when it is pgvector that makes its table: no settings
    read here). Nothing -- not even a catalog read -- until :func:`in_place`,
    and in a database that holds no rule of Kazma's (another server's memory
    mirror) one read only, safe on the store's own path: its session is not
    touched. Each table's rule is put in place with the catalog path pinned
    for it (:func:`_apply_table`), the store's own given back after.
    """
    if not _in_place:
        return []
    names = [t.split(".")[-1].strip('"') for t in made]
    all_rules = rules(vector_table)
    ruled = [t for t in names if t in all_rules]
    if not ruled or not _holds_rules(cur):
        return []
    done: list[str] = []
    for table in ruled:
        done += _apply_table(cur, table, all_rules[table])
    if done:
        logger.info("[row_security] a new table's rule: %s", "; ".join(done))
    return done


def after_checkpointer_setup(url: str) -> list[str]:
    """The checkpointer's tables' rules, after LangGraph's ``setup()`` made
    them (it runs ``CREATE INDEX CONCURRENTLY``, outside any transaction of
    ours). Blocking: called through ``asyncio.to_thread``. Nothing until
    :func:`in_place`, and nothing where the database holds no rule."""
    if not _in_place:
        return []
    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        if not _holds_rules(cur):
            return []
    return apply(url, tables=_CHECKPOINT_TABLES, vector_table="").changed


# ── the proof ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StrayRows:
    """Rows whose space is not one Kazma knows (review M6): listed, never guessed."""

    table: str
    space: str
    rows: int
    why: str


def _strays(cur: Any, table: str, rule: Rule, known: set[str]) -> list[StrayRows]:
    from kazma_core.spaces.scope import valid_space_id

    # A name from the rules, quoted; the expression is the rule's own text.
    # Before the rules were ever put in place the checkpoints have no space
    # column: every row there is the owner's, as it will be once it is added
    # (step 2 review M1: the check this exists for failed on live).
    space = rule.expression if not rule.column or _has_column(cur, table, rule.column) else f"'{_OWNER_SPACE}'"
    sql = f"SELECT {space} AS space, count(*) FROM {_quoted(table)} GROUP BY 1"  # noqa: S608  # nosec B608 - a rule's table, quoted
    out: list[StrayRows] = []
    for space, count in _rows(cur, sql):
        space = str(space)
        if space in known or space in rule.own:
            continue
        why = "not a space id" if not valid_space_id(space) else "a space the registry does not know"
        out.append(StrayRows(table, space, int(count), why))
    return out


def space_rows(url: str, known: Iterable[str], *, vector_table: str | None = None) -> list[StrayRows]:
    """Every row whose space the registry does not know, by table and space,
    as the owner and read-only (review M6). An empty list is the answer the
    lock needs before it may be armed: such rows would be no space's. It
    groups every space's table in full (L8: on a live install, when idle)."""
    all_rules = rules(vector_table if vector_table is not None else _configured_vector_table())
    spaces = set(known)
    out: list[StrayRows] = []
    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        for table in _present(cur, all_rules):
            rule = all_rules[table]
            if rule.kind == _SPACE:
                out += _strays(cur, table, rule, spaces)
    return out


@dataclass
class Proof:
    """What :func:`prove` found: empty lists are a lock that holds."""

    findings: list[Finding] = field(default_factory=list)
    strays: list[StrayRows] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    #: Memory's copies in this database against the local rows' own space
    #: (step 6; 0b delta review L-b): each a reason the lock must not arm.
    copies: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def holds(self) -> bool:
        return (not self.failed and not self.strays and not self.copies
                and not any(f.blocking for f in self.findings))


#: A space no registry holds (not a valid space id, so never one): the proof
#: reads each table in it and must find nothing.
_NO_SPACE = "kazma proof: no such space"


def _raises_unset(conn: Any, sql: str) -> bool:
    """*sql* run with no space set raises ``insufficient_privilege``."""
    import psycopg

    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.fetchall()
    except psycopg.errors.InsufficientPrivilege:
        conn.rollback()
        return True
    conn.rollback()
    return False


def _names_resolve_to_rules(conn: Any, tables: list[str]) -> list[str]:
    """On a space connection, each rule's table named as Kazma's statements
    name it -- with no schema -- is ``public``'s: its search path is the
    pinned one (:data:`PINNED_OPTIONS`), and no other schema's view or table
    of that name answers in its place (S4-01 step 6 review)."""
    failed: list[str] = []
    pinned = PINNED_OPTIONS[0].split("=", 1)[1]
    with conn.cursor() as cur:
        path = _one(cur, "SELECT pg_catalog.current_setting('search_path')")
        if str(path).replace(" ", "") != pinned:
            failed.append(f"the space connection's search path is {path!r}, not the pinned {pinned!r}")
        for table in tables:
            bare = '"' + table.replace('"', '""') + '"'
            if not _one(cur, "SELECT pg_catalog.to_regclass(%s) IS NOT DISTINCT FROM pg_catalog.to_regclass(%s)", (bare, _quoted(table))):
                failed.append(f"{table}: named with no schema, it is not public.{table} on the space connection")
    conn.rollback()
    return failed


def _space_checks(conn: Any, owner_counts: dict[str, int], all_rules: dict[str, Rule]) -> list[str]:
    import psycopg

    failed: list[str] = []
    with conn.cursor() as cur:
        who = _one(cur, "SELECT current_user::text")
    conn.rollback()
    if who != SPACE_ROLE:
        return [f"the space connection runs as {who}, not {SPACE_ROLE}: a pooler that drops start options "
                "would leave every row open"]
    if not _raises_unset(conn, f"SELECT {SPACE_FUNCTION}()"):
        failed.append(f"{SPACE_FUNCTION}() answers with no space set")
    failed += _names_resolve_to_rules(conn, list(owner_counts))
    for table, count in owner_counts.items():
        rule = all_rules[table]
        q = _quoted(table)
        if rule.kind != _SPACE:
            denied = _raises_unset(conn, f"SELECT 1 FROM {q} LIMIT 0")  # noqa: S608  # nosec B608 - a rule's table, quoted
            if denied == bool(rule.rights):
                failed.append(f"{table}: the space role {'may not' if rule.rights else 'may'} read it")
            continue
        with conn.cursor() as cur:
            active = _one(cur, "SELECT row_security_active(pg_catalog.to_regclass(%s))", (q,))
        conn.rollback()
        if not active:
            failed.append(f"{table}: row security is not active for the space role")
        if count and not _raises_unset(conn, f"SELECT 1 FROM {q} LIMIT 1"):  # noqa: S608  # nosec B608 - a rule's table, quoted
            failed.append(f"{table}: a statement with no space set did not raise")
        try:
            with conn.transaction(), conn.cursor() as cur:
                cur.execute("SELECT pg_catalog.set_config(%s, %s, true)", (SPACE_SETTING, _NO_SPACE))
                seen = _one(cur, f"SELECT count(*) FROM {q}")  # noqa: S608  # nosec B608 - a rule's table, quoted
        except psycopg.Error as exc:
            failed.append(f"{table}: could not be read in a space ({type(exc).__name__})")
            conn.rollback()
            continue
        if seen:
            failed.append(f"{table}: a space that does not exist sees {seen} of {count} rows")
    return failed


def _compare_memory_copies(proof: Proof, cur: Any, known: Iterable[str]) -> None:
    """Memory's copies in this database against the local rows' own space
    (``memory.copy_spaces``; step 6, 0b delta review L-b): a mismatch, a
    local memory of no space, or a copy whose address cannot be told is a
    reason not to arm. Memory is an optional part."""
    import sqlite3

    try:
        from kazma_core.memory.copy_spaces import compare_copies
    except ImportError:
        return
    try:
        found = compare_copies(cur, known)
    except sqlite3.Error as exc:
        proof.copies.append(f"the local memory store could not be read ({type(exc).__name__}): its rows' "
                            "spaces were not compared with their copies'")
        return
    proof.copies += found.problems
    proof.notes += found.notes


def prove(url: str, known: Iterable[str], *, vector_table: str | None = None) -> Proof:
    """Whether the lock holds in the database at *url*, read-only.

    The catalog equals the rules (:func:`check`), every row's space is known
    (:func:`space_rows`), memory's copies here name each row's space as its
    local row does and every local memory is a space's
    (``memory.copy_spaces``, step 6), and on a connection as the space role each space's
    table is under row security, raises with no space set, and shows nothing
    of a space that does not exist while its owner counts its rows. The
    install's tables are refused to it. Nothing is written: the space
    connection only reads, and each of its transactions ends there. It
    counts and groups every space's table in full as the owner (L8: run it on
    a live install when it is idle).
    """
    import psycopg

    known = set(known)
    table = vector_table if vector_table is not None else _configured_vector_table()
    all_rules = rules(table)
    proof = Proof(findings=check(url, vector_table=table or "", reference=True),
                  strays=space_rows(url, known, vector_table=table or ""))
    # What stopped it, in the finding's own words (delta review N2).
    role = [f.problem for f in proof.findings if f.subject == SPACE_ROLE and f.blocking]
    if role:
        proof.failed.append(f"the space role ({'; '.join(role)}): nothing could be read as it")
        return proof
    function = [f.problem for f in proof.findings if f.subject == f"public.{SPACE_FUNCTION}()" and f.blocking]
    if function:
        proof.failed.append(f"the policies' function ({'; '.join(function)}): no space could be read")
        return proof
    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        counts = {t: int(_one(cur, f"SELECT count(*) FROM {_quoted(t)}"))  # noqa: S608  # nosec B608 - a rule's table, quoted
                  for t in _present(cur, all_rules)}
        # Memory's comparison names its tables without a schema: public's,
        # for its own transaction only.
        with conn.transaction():
            cur.execute("SELECT pg_catalog.set_config('search_path', 'public', true)")
            _compare_memory_copies(proof, cur, known)
    try:
        with _space_connect(url) as conn:
            proof.failed += _space_checks(conn, counts, all_rules)
    except psycopg.OperationalError as exc:
        proof.failed.append(f"Kazma's login could not sign in as {SPACE_ROLE} ({type(exc).__name__})")
    return proof


# ── the space half of a pool (S4-01 step 3; armed in tests only) ────────
#
# Once armed, a checkout of Kazma's own database asks whose statements these
# are: a space's go to a pool that signs in as the space role, with the
# space set for the transaction; the install's to the owner's pool as today;
# nothing said is refused before anything is sent (design 3 and 6). Nothing
# arms it yet but tests: arming at start is step 6. Not armed, a pool takes
# today's path and sends nothing more.

_armed = False


def armed() -> bool:
    """True once the second lock is armed in this process."""
    return _armed


def _arm(value: bool = True) -> None:
    """Arm (or disarm) the second lock in this process, with no question
    asked: the tests' seam. The product arms through :func:`arm` and
    disarms through :func:`disarm` (``db.second_lock``)."""
    global _armed
    _armed = value


class ArmingRefused(RuntimeError):
    """The second lock may not be armed now (S4-01 step 6)."""


def arm() -> None:
    """Arm the second lock in this process: only with Spaces enforced by its
    stored switch (S4-01 step 6). With Spaces off every request is the
    owner's and work names no space, so armed every unbound statement would
    be refused for the life of the process (step 3 review M3). Called at
    the server's start by ``db.second_lock.arm_at_start``, after
    :func:`apply` and :func:`prove`; raises :class:`ArmingRefused`."""
    from kazma_core.spaces.scope import enforced_by_switch

    if not enforced_by_switch():
        raise ArmingRefused("Spaces is not enforced: the second lock arms only once Spaces is on")
    _arm(True)


def disarm() -> bool:
    """Disarm the second lock in this process; whether it was armed. Spaces
    switched off at run time does it (``db.second_lock``): from then on
    every checkout is the install's, as before Spaces."""
    was = _armed
    _arm(False)
    return was


def _refusal_base() -> type:
    from kazma_core.spaces.scope import NoSpaceBound

    return NoSpaceBound


class _SecondTransaction(_refusal_base()):  # type: ignore[misc]
    """A statement after the checkout's own transaction ended: it has no
    space, and the policy would answer it with nothing found when no row is
    reached (review M4). A refusal (``NoSpaceBound``): no other store answers
    for it (H2)."""


class _NestedInstallCheckout(_refusal_base()):  # type: ignore[misc]
    """An install checkout while this context holds a space one: a space
    transaction holding a lock the install's statement waits for would wait
    for good, and Postgres sees no deadlock (review M13). A refusal, like
    ``NoSpaceBound``."""


class _NestedSpaceCheckout(_refusal_base()):  # type: ignore[misc]
    """A space checkout while this context holds one: the second connection
    can wait for a lock the first holds (a ``FOR UPDATE`` row), for good
    (step 3 review L5). A refusal, unless :func:`space_inside_a_space`
    declares it."""


class _NotASpace(_refusal_base()):  # type: ignore[misc]
    """A space id of no space's shape: refused before a connection is asked
    for (step 3 review L4)."""


class _NotTheSpaceRole(_refusal_base()):  # type: ignore[misc]
    """A space checkout's connection was not the space role: a role a
    checkout set for its session, or a pooler. Closed and refused, never used
    (step 3 review M1)."""


#: The space a checkout of this context holds, while it holds one.
_holding: contextvars.ContextVar[str] = contextvars.ContextVar("kazma_space_checkout", default="")
#: Why an install checkout inside a space one is declared safe, when it is.
_nested_said: contextvars.ContextVar[str] = contextvars.ContextVar("kazma_nested_install", default="")
#: Why a space checkout inside a space one is declared safe, when it is.
_nested_space_said: contextvars.ContextVar[str] = contextvars.ContextVar("kazma_nested_space", default="")


def checkout_space() -> str:
    """Whose statements a checkout of Kazma's own database is for, once armed:
    a space's id, or ``""`` for the install's (said by
    ``row_work.install_statements`` or ``scope.install_work``).

    Nothing said raises ``NoSpaceBound`` before any statement is sent (design
    6.1): no fallback to the owner's space. A space id of no space's shape
    raises :class:`_NotASpace` (L4). While this context holds a space
    checkout, another checkout raises -- :class:`_NestedInstallCheckout`
    (review M13) or :class:`_NestedSpaceCheckout` (step 3 review L5) --
    unless :func:`install_inside_a_space` or :func:`space_inside_a_space`
    declares it. No I/O."""
    from kazma_core.spaces.row_work import Door
    from kazma_core.spaces.scope import NoSpaceBound, valid_space_id

    door = Door.now()
    if door is None:
        raise NoSpaceBound("a statement to Kazma's database said no space and no install door: refused before "
                           "it was sent (Spaces S4-01)")
    held = _holding.get()
    if door.space:
        if not valid_space_id(door.space):
            raise _NotASpace(f"not a space id: {door.space!r}")
        if held and not _nested_space_said.get():
            raise _NestedSpaceCheckout(f"a checkout of space {door.space} while this context holds one of "
                                       f"space {held}")
        return door.space
    if held and not _nested_said.get():
        raise _NestedInstallCheckout(f"an install checkout while this context holds a checkout of space {held}")
    return ""


@contextmanager
def _declared(var: contextvars.ContextVar[str], reason: str) -> Iterator[None]:
    if not reason.strip():
        raise ValueError("a declared nested checkout needs its reason")
    token = var.set(reason.strip())
    try:
        yield
    finally:
        var.reset(token)


@contextmanager
def install_inside_a_space(reason: str) -> Iterator[None]:
    """Declare an install checkout made while a space one is held safe:
    *reason* says why no lock of the space transaction is waited for."""
    with _declared(_nested_said, reason):
        yield


@contextmanager
def space_inside_a_space(reason: str) -> Iterator[None]:
    """Declare a space checkout made while another is held safe: *reason*
    says why the second waits for no lock the first holds."""
    with _declared(_nested_space_said, reason):
        yield


@contextmanager
def holding(space: str) -> Iterator[None]:
    """This context holds a checkout of *space* for the block (M13)."""
    token = _holding.set(space)
    try:
        yield
    finally:
        _holding.reset(token)


_space_class: type | None = None


def space_connection_class() -> type:
    """The space half's connection: after its checkout's transaction ends
    (a commit or a rollback), the next statement is refused, never run with
    no space (review M4). Reset when the pool takes it back."""
    global _space_class
    if _space_class is None:
        import psycopg

        def _refuse_spent(conn: Any) -> None:
            if conn._kazma_out and conn._kazma_spent:
                raise _SecondTransaction("a second transaction in one checkout has no space: check out again")

        class SpaceCursor(psycopg.Cursor):  # type: ignore[type-arg,misc]
            """A cursor made in the checkout's transaction refuses to run
            after it ended, as a new one does (step 3 review L1)."""

            def execute(self, *args: Any, **kwargs: Any) -> Any:
                _refuse_spent(self.connection)
                return super().execute(*args, **kwargs)

            def executemany(self, *args: Any, **kwargs: Any) -> Any:
                _refuse_spent(self.connection)
                return super().executemany(*args, **kwargs)

            def copy(self, *args: Any, **kwargs: Any) -> Any:
                _refuse_spent(self.connection)
                return super().copy(*args, **kwargs)

            def stream(self, *args: Any, **kwargs: Any) -> Any:
                _refuse_spent(self.connection)
                return super().stream(*args, **kwargs)

        class SpaceConnection(psycopg.Connection):  # type: ignore[type-arg,misc]
            _kazma_out = False
            _kazma_spent = False

            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                self.cursor_factory = SpaceCursor

            def commit(self) -> None:
                super().commit()
                self._kazma_spent = True

            def rollback(self) -> None:
                super().rollback()
                self._kazma_spent = True

            def cursor(self, *args: Any, **kwargs: Any) -> Any:
                _refuse_spent(self)
                return super().cursor(*args, **kwargs)

        _space_class = SpaceConnection
    return _space_class


def begin_space(conn: Any, space: str) -> None:
    """Open the checkout's transaction in *space*: ``BEGIN`` and the setting
    in one message, so psycopg finds the connection in a transaction and
    sends no ``BEGIN`` of its own (design 3). Blocking libpq: the sync pool's
    caller only, never on the loop (review H4). Its result is read: a dead
    backend or a refused setting raises psycopg's error, so the pool discards
    the connection and §44 sees an outage (review M3).

    The same message reads ``current_user``: a connection that is not the
    space role -- a session ``SET ROLE NONE`` a checkout left, a pooler -- is
    closed and refused, never used (step 3 review M1: the next checkout, in
    another space, ran as the owner and saw every row)."""
    import psycopg
    from psycopg import pq

    from kazma_core.spaces.scope import valid_space_id

    if not valid_space_id(space):
        raise _NotASpace(f"not a space id: {space!r}")
    literal = pq.Escaping(conn.pgconn).escape_literal(space.encode())
    result = conn.pgconn.exec_(b"BEGIN; SELECT set_config('" + SPACE_SETTING.encode() + b"', " + literal
                               + b", true), current_user::text")
    if result.status != pq.ExecStatus.TUPLES_OK:
        said = (result.error_message or b"").decode(errors="replace").strip()
        raise psycopg.OperationalError(f"the checkout could not set its space ({said or 'no answer'})")
    who = (result.get_value(0, 1) or b"").decode(errors="replace")
    if who != SPACE_ROLE:
        conn.close()  # the pool discards a closed connection: never handed out again
        raise _NotTheSpaceRole(f"a space checkout's connection was {who or 'no role'}, not {SPACE_ROLE}: "
                               "closed and refused")
    conn._kazma_out, conn._kazma_spent = True, False


#: What a space connection's session is given back as, before the next
#: checkout (step 3 review M1, delta review N1): both halves send it.
_RESET_SESSION = "CLOSE ALL; UNLISTEN *; SELECT pg_catalog.pg_advisory_unlock_all(); RESET ALL; RESET ROLE; DISCARD TEMP"


def end_space(conn: Any) -> None:
    """The pool took the connection back: it belongs to no checkout, and
    what a checkout set for the session is taken back before the next one
    (step 3 review M1). ``RESET ALL`` leaves the role (a session ``SET ROLE
    NONE`` made the next checkout the owner); ``RESET ROLE`` is the start
    option's again; a temporary table one space made is gone before another
    space's checkout, and so are a cursor held past its commit (it read the
    first space's rows into the next checkout), what the session listens
    to, and its advisory locks (delta review N1). Not ``DISCARD ALL``: it
    drops psycopg's prepared statements under it. Raising discards the
    connection."""
    import psycopg
    from psycopg import pq

    conn._kazma_out = False
    result = conn.pgconn.exec_(_RESET_SESSION.encode())
    if result.status != pq.ExecStatus.COMMAND_OK:
        said = (result.error_message or b"").decode(errors="replace").strip()
        raise psycopg.OperationalError(f"a space connection could not be reset ({said or 'no answer'})")


def check_space_role(conn: Any) -> None:
    """Every new connection of the space half must be the space role: a
    pooler that drops start options would hand out the owner, who sees every
    row (review M10). Asked of each connection, not once at arming."""
    import psycopg

    global _role_refused
    with conn.cursor() as cur:
        who = _one(cur, "SELECT current_user::text")
    conn.rollback()
    if who != SPACE_ROLE:
        _role_refused = (time.monotonic(), str(who))
        raise psycopg.OperationalError(f"the space pool signed in as {who}, not {SPACE_ROLE}")


#: When a new space connection was last refused for its role, and as whom.
_role_refused: tuple[float, str] = (0.0, "")
#: When each kind of space half failure was last said.
_half_said: dict[str, float] = {}


def say_space_half_failed(signin_refused: str | None, failure: str) -> None:
    """A space checkout failed while Kazma's login signs in: the space
    half's own problem, never the outage of §44 (review M1), said in words
    that tell its kinds apart (step 3 review L3): the space role refused at
    sign-in; connections signed in as another role (M10); or both logins
    sign in, and the pool was full or its connection broke. Each kind at
    most once a minute."""
    now = time.monotonic()
    at, who = _role_refused
    if signin_refused:
        kind = "sign-in"
        text = (f"the space role cannot sign in while Kazma's login can ({signin_refused}): a space's statements "
                "are refused until it can (deploy/postgres/kazma_app_role.sql)")
    elif who and now - at < 60.0:
        kind = "role"
        text = (f"the space half's connections sign in as {who}, not {SPACE_ROLE}: a pooler or the address "
                "drops the start option, and a space's statements are refused until it does not")
    else:
        kind = "pool"
        text = (f"a space checkout failed ({failure}) while both logins sign in: the space half's pool was full "
                "or its connection broke; not an outage")
    if now - _half_said.get(kind, -1e9) < 60.0:
        return
    _half_said[kind] = now
    logger.warning("[row_security] %s", text)


# ── the checkpointer's door (S4-01 step 4) ──────────────────────────────
#
# The checkpointer's pool is psycopg's async pool, on the loop, autocommit
# (LangGraph's ``setup()`` makes indexes concurrently). Its checkout asks the
# same question as the shared pool's: whose statements these are. Its
# opening message goes with ``await conn.execute(..., prepare=False)``:
# ``pgconn.exec_`` blocks the loop for the server's whole answer (review H4),
# and the pool prepares every statement at once, which two commands cannot be.


def checkpoint_door() -> str | None:
    """Whose statements a checkpointer checkout is for. None: today's path
    -- Spaces not enforced and the lock not armed, or, not armed, the
    install's door or nothing said. Armed, :func:`checkout_space`'s answer:
    ``""`` the install's, a space's id, nothing said refused. Enforced and not
    armed, a space's id too: its transaction is opened in the space on the
    owner's connection, so what it writes is stamped with it (review M7:
    armed or not). No I/O."""
    if armed():
        return checkout_space()
    from kazma_core.spaces.row_work import Door
    from kazma_core.spaces.scope import spaces_enforced, valid_space_id

    if not spaces_enforced():
        return None
    door = Door.now()
    if door is None or not door.space or not valid_space_id(door.space):
        return None
    return door.space


class _KeepLatestRefused(_refusal_base()):  # type: ignore[misc]
    """``aprune`` keeping the latest checkpoints, in a space's checkout
    (Spaces enforced, armed or not): it sets its transaction's isolation
    inside the checkout's own ``BEGIN`` and fails with 25001 (review L1).
    Kazma never calls it; the ``delete`` strategy works."""


async def begin_space_async(conn: Any, space: str, *, role: bool) -> None:
    """``BEGIN`` and the space in one message on a checkpointer connection,
    awaited and not prepared (review H4). With *role* (the space half), the
    same message reads ``current_user``: anything but the space role is
    closed and refused (step 3 review M1)."""
    from psycopg import pq

    from kazma_core.spaces.scope import valid_space_id

    if not valid_space_id(space):
        raise _NotASpace(f"not a space id: {space!r}")
    literal = pq.Escaping(conn.pgconn).escape_literal(space.encode()).decode()
    import asyncio

    import psycopg

    try:
        cur = await conn.execute(f"BEGIN; SELECT set_config('{SPACE_SETTING}', {literal}, true), "
                                 "current_user::text", prepare=False)
    except (psycopg.Error, OSError, asyncio.CancelledError):
        await _rollback_space_async(conn)  # a BEGIN whose setting failed ends here, never left open
        raise
    who = ""
    while True:
        result = cur.pgresult
        if result is not None and result.status == pq.ExecStatus.TUPLES_OK:
            who = (result.get_value(0, 1) or b"").decode(errors="replace")
            break
        if not cur.nextset():
            break
    if role and who != SPACE_ROLE:
        await conn.close()  # the pool discards a closed connection
        raise _NotTheSpaceRole(f"a space checkout's connection was {who or 'no role'}, not {SPACE_ROLE}: "
                               "closed and refused")


async def end_space_transaction_async(conn: Any, ok: bool) -> None:
    """The checkout's transaction ends: ``COMMIT`` when its block ended
    well (a failure is the caller's: its write did not happen), else
    ``ROLLBACK``; a rollback that cannot be sent closes the connection,
    which the pool discards and the server rolls back."""
    if ok:
        await conn.execute("COMMIT", prepare=False)
        return
    await _rollback_space_async(conn)


async def _rollback_space_async(conn: Any) -> None:
    """``ROLLBACK`` on a checkpointer connection, bounded; one that cannot be
    sent closes the connection, which the pool discards and the server rolls
    back."""
    import asyncio

    import psycopg

    if conn.closed:
        return
    try:
        await asyncio.wait_for(conn.execute("ROLLBACK", prepare=False), timeout=5.0)
    except (psycopg.Error, OSError, TimeoutError) as exc:
        logger.debug("[row_security] a checkpointer rollback failed (%s): the connection is closed",
                     type(exc).__name__)
        await conn.close()


async def check_space_role_async(conn: Any) -> None:
    """:func:`check_space_role` for the checkpointer's space half."""
    import psycopg

    global _role_refused
    cur = await conn.execute("SELECT current_user::text", prepare=False)
    who = (cur.pgresult.get_value(0, 0) or b"").decode(errors="replace") if cur.pgresult is not None else ""
    if who != SPACE_ROLE:
        _role_refused = (time.monotonic(), who)
        raise psycopg.OperationalError(f"the space pool signed in as {who or 'no role'}, not {SPACE_ROLE}")


async def end_space_async(conn: Any) -> None:
    """:func:`end_space` for the checkpointer's space half: the session given
    back before the next checkout. Raising discards the connection."""
    await conn.execute(_RESET_SESSION, prepare=False)
