"""Count, export and erase one space, store by store (Spaces S1-27).

Every store, family and data-folder entry already says how it keeps a space
apart (``store_registry.SPACE_RULES``). This module acts on it:

* every table of every ``row`` store says how its rows are found for one
  space (:data:`TABLE_RULES`, else a space column, else its thread): by a
  space column (``tenant_id``, ``tenant``, ``space``, ``space_id``), by the
  space's threads (``thread_scopes.db``), by a field of a JSON column, by the
  ids of rows found before it (a summary's sources, a job's events), by the
  space's chat-app chats (a chat app's waiting messages and replies), or kept
  with the reason it holds no space's data. A table that says none of these
  is refused (:class:`SpaceDataRefused` ``unknown_table``): an erase never
  skips a table it cannot read, and ``tests/test_space_export_erase.py`` fails
  on one;
* every table of Kazma's Postgres (``db.pg_backup.KAZMA_PG_TABLES``: chats,
  checkpoints, swarm tasks, documents, memory's copy), memory's copy where it
  is a database of its own, and pgvector's table: a table's rows are found by
  its rule in ``db.row_security.RULES`` -- the one answer to whose row it is,
  which the second lock enforces too -- or the table is kept, with why
  (:data:`PG_KEPT`); a table with neither is refused like a SQLite one. Each
  database's rows go in one transaction, as the tables' owner. The SQLite
  stores a Postgres install still keeps (memory, scheduling, Knowledge, the
  thread records, the vault...) are walked as on any install;
* memory's Neo4j copy, when one is configured: the space's edges and the
  nodes they leave alone are deleted by its tenant (an erase is refused
  before anything changes while Neo4j cannot be reached); memory's remote
  vector index (Qdrant) the same way, by the space each point names;
* the settings (``tenant.<id>.`` keys, the mappings kept by space, a chat's
  state keyed by its thread), read as stored (:func:`space_settings`, never
  resolved: an export writes a secret as ``{"secret": true}``), and the
  vault's secrets (the space's rows and names), through their own stores, so
  a cache never serves a deleted value;
* the space's folders (``spaces.files``) and its documents' files;
* its Knowledge libraries through ``knowledge_lifecycle.delete_library``,
  which also drops their vectors and fetched pages;
* last, the space and its memberships leave the identity store, recorded.

An erase that stopped half way is run again (the space stays closed): the
rows found by a thread or by another store's ids go before the store that
lists them, the thread records last (:func:`_erase_order`), so a second run
still finds them.

:func:`count_space` answers how many rows and files each store holds for the
space (never a word of them); :func:`export_space` writes them to a zip;
:func:`erase_space` removes them. Who may call which is the routes' rule
(``kazma_ui.spaces_api``): the admin counts, the space's owner exports and
erases, the admin erases the closed space of a deleted person (plan 4.10).

The owner's personal space is never erased (it holds the install's own data,
and rows written before Spaces with no space at all). Moving a space to
another install (``spaces.space_move``) is not done on a Postgres install yet.

Blocking: call it off the event loop.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import sqlite3
import stat
import sys
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id
from kazma_core.workspace.real_paths import is_linked

__all__ = [
    "PG_KEPT",
    "SpaceDataRefused",
    "TABLE_RULES",
    "count_space",
    "erase_space",
    "export_space",
    "forget_chat_state",
    "space_settings",
    "store_paths",
]

logger = logging.getLogger(__name__)

#: The columns that name a row's space, in the order they are looked for.
_SPACE_COLUMNS = ("tenant_id", "tenant", "space", "space_id")
#: FTS5's own tables beside a virtual table; purged, never read.
_FTS_SHADOWS = ("_data", "_idx", "_content", "_docsize", "_config")
_CHUNK = 400


#: Said when a file move of the space could not be waited for: its export
#: would miss the file, its erase could be put back.
_FILES_MOVING = "A file of the space is being moved. Try again in a minute."


#: Said when the erase could not remove a file: the space stays closed, and the
#: erase is run again.
_FILES_REMAIN = "A file of the space could not be deleted. Nobody can open the space; erase it again to finish."


class SpaceDataRefused(ValueError):
    """Nothing was counted, exported or erased; ``code`` says why."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        #: Kazma's sentence, which the page shows (``errors.refusal_message``).
        self.message = message


@dataclass(frozen=True)
class TableRule:
    """How one table's rows are found for a space.

    ``how``: ``column`` (*column* = the space id), ``thread`` (``thread_id``
    among the space's threads), ``json`` (*path* of the JSON in *column* =
    the space id), ``ids`` (*column* among the ids :func:`_context` found
    under *ids*), ``follows`` (an FTS5 index kept by its table's triggers:
    nothing to find, its words are purged after), ``chat`` (a chat-app
    store's row: *column* is the SQL of the row's chat, ``<platform>:<chat>``,
    found among the space's chats; *sender*, when set, the column of the
    sender's chat-app account, found among the space's person's; *stamp*,
    when set, the JSON column a reply of a person's work names its space in,
    at *path*), ``keep`` (holds no space's data; *why* says so).
    """

    how: str
    column: str = ""
    path: str = ""
    ids: str = ""
    why: str = ""
    sender: str = ""
    stamp: str = ""


def _keep(why: str) -> TableRule:
    return TableRule("keep", why=why)


def _ids(column: str, ids: str) -> TableRule:
    return TableRule("ids", column=column, ids=ids)


def _json(column: str, path: str) -> TableRule:
    return TableRule("json", column=column, path=path)


def _chat(chat: str, *, sender: str = "", stamp: str = "", path: str = "") -> TableRule:
    return TableRule("chat", column=chat, sender=sender, stamp=stamp, path=path)


#: The chat a message the inbox keeps came in: its platform and the chat its
#: context names (a Telegram chat, a Discord or Slack channel).
_INBOX_CHAT = ("\"platform\" || ':' || CASE WHEN json_valid(\"context\") THEN COALESCE("
               "json_extract(\"context\", '$.chat_id'), json_extract(\"context\", '$.channel_id')) END")

#: The tables a space column or a thread id does not answer. ``*`` for every
#: store that holds the table.
TABLE_RULES: dict[tuple[str, str], TableRule] = {
    # memory: the queue names its tenant inside the payload; derived tables
    # follow the rows they were made from.
    ("*", "memory_task_queue"): _json("payload_json", "$.tenant_id"),
    ("*", "memory_summary_sources"): _ids("summary_id", "summaries"),
    ("*", "memory_summary_parts"): _ids("rollup_id", "summaries"),
    # The copies' queues hold ids only; the sync needs what the erase's own
    # deletes queue to take the space's rows out of the graph copy.
    ("*", "memory_mirror_outbox"): _keep("ids only: what the Postgres copy is sent next"),
    ("*", "memory_graph_outbox"): _keep("ids only: what the Neo4j copy is sent next (the erased facts' edges go)"),
    ("*", "memory_forget_applied"): _keep("the install's forget journal marks: sequence numbers only"),
    ("*", "memory_reconcile_state"): _keep("the install's reconcile cursors, by chat store row: no words"),
    ("*", "memory_incidents"): _keep("the install's open memory incidents: a name, a time and counts"),
    ("*", "memory_change_seq"): _keep("the install's one change counter for the memory sweeps: a number"),
    ("*", "memory_sweep_cursors"): _keep("the install's memory sweep cursors: names, numbers and times"),
    ("*", "commitment_events"): _ids("commitment_id", "commitments"),
    # scheduling
    ("cron.db", "cron_events"): _ids("job_id", "jobs"),
    ("cron.db", "cron_alerts"): _ids("job_id", "jobs"),
    # the swarm: a task names its space inside its metadata (S1-15)
    ("swarm_tasks.db", "swarm_tasks"): _json("metadata", "$.tenant_id"),
    ("swarm_tasks.db", "kazma_swarm_tasks"): _json("metadata", "$.tenant_id"),
    # The approval bus makes this table the first time a process watches for
    # approvals (safety.bus_bridge): it is on every install that ran one.
    ("hitl_gates.db", "hitl_watchers"): _keep("which Kazma processes watch for approval requests: "
                                           "a heartbeat per process, no space's content"),
    ("swarm_tasks.db", "swarm_worker_metrics"): _keep("counts per worker; workers are the install's"),
    ("swarm_tasks.db", "kazma_swarm_worker_metrics"): _keep("counts per worker; workers are the install's"),
    ("pipeline_logs.db", "pipeline_logs"): _ids("correlation_id", "swarm_tasks"),
    # Knowledge: a library carries its space; what it holds follows it
    ("knowledge.db", "knowledge_chunks"): _ids("library_id", "libraries"),
    ("knowledge.db", "knowledge_chunks_fts"): _ids("library_id", "libraries"),
    ("knowledge.db", "knowledge_pages_gone"): _ids("library_id", "libraries"),
    ("knowledge.db", "knowledge_vector_status"): _ids("library_id", "libraries"),
    ("knowledge.db", "knowledge_meta"): _keep("the store's own version marks"),
    ("knowledge.db", "knowledge_removals_due"): _keep(
        "removals deleted libraries still owe (ids and a date, no content): the repair pass finishes them"),
    ("knowledge.db", "knowledge_library_closures"): _keep(
        "closures to new documents of libraries being deleted (ids, a time and the process holding "
        "each, no content): they go with the library's rows or when the delete ends"),
    # The space columns added after the first CREATE (S1-13, S1-14).
    ("knowledge.db", "knowledge_libraries"): TableRule("column", column="tenant_id"),
    ("cron.db", "cron_jobs"): TableRule("column", column="tenant_id"),
    # X: the reply bot answers the owner's account (the admin's)
    ("x_replies.db", "x_closed_threads"): _keep("the reply bot's closed conversations; the bot is the owner's"),
    ("x_replies.db", "x_mentions_cursor"): _keep("the reply bot's place in the mentions; the bot is the owner's"),
    # The X post ledger and the X API's call record are found by their space
    # column (``tenant_id``, added to both): until 2026-12 a "no space column"
    # rule kept them, and a space's post texts and its calls' whole request
    # and response bodies outlived its erase.
    ("documents.db", "document_audit_gc_control"): _keep("the audit prune's own switch"),
    ("*", "document_intake_mutex"): _keep("the intake admission's one lock row: no words"),
    # The chat apps' rows are the space's chats' (stage 3: each person links
    # their own chat app, a group is bound to one shared space): until
    # 2026-12 they were kept as "the owner's until stage 3", and a deleted
    # person's waiting messages and replies outlived the erase of their space.
    ("chat_inbox.db", "inbox"): _chat(_INBOX_CHAT, sender="sender_id"),
    ("chat_outbox.db", "outbox"): _chat('"target_id"', stamp="payload", path="$.context_metadata.kazma_turn_of[0]"),
    ("chat_outbox.db", "owed_notices"): _chat('"target_id"'),
    ("callbacks.db", "callbacks"): _keep(
        "button tokens and what each stands for: an action and an approval's or a task's id, no words; "
        "each is gone a day after it was made"),
    ("vault.db", "vault_meta"): _keep("the vault's own salt and version"),
    # A repeat card's answers carry the space of the receipts they answer
    # (effect_journal.record_answer): a space's count, export and erase take them.
    ("tool_effects.db", "tool_effect_answers"): TableRule("column", column="space"),
}

#: Stores this module reaches through their own code, not by table.
_OWN_CODE = ("settings.db", "vault.db")


def _table_rule(store: str, table: str, columns: set[str], *, virtual_fts: bool = False) -> TableRule | None:
    """The rule of *table* in *store*, or None when it says none."""
    explicit = TABLE_RULES.get((store, table)) or TABLE_RULES.get(("*", table))
    if explicit is not None:
        return explicit
    for column in _SPACE_COLUMNS:
        if column in columns:
            return TableRule("column", column=column)
    if virtual_fts:
        return TableRule("follows")
    if "thread_id" in columns:
        return TableRule("thread")
    return None


# ── where the stores are ────────────────────────────────────────────────


def store_paths() -> list[tuple[str, Path]]:
    """``(store name, file)`` for every ``row`` store file that exists."""
    from kazma_core import paths
    from kazma_core.store_registry import SPACE_RULES

    located: dict[str, Callable[[], str | Path]] = {
        "memory_state.db": paths.primary_memory_db,
        "memory_ops.db": paths.memory_ops_db,
        "memory_forget_journal.db": paths.memory_forget_journal_db,
        "checkpoints.db": paths.checkpoints_db,
        "knowledge.db": paths.knowledge_db,
        "snapshots.db": paths.snapshots_db,
        "swarm_tasks.db": paths.swarm_tasks_db,
    }
    def _document_store(name: str) -> Callable[[], Path]:
        def _where() -> Path:
            from kazma_core.documents.config import get_document_storage_root

            return Path(get_document_storage_root()) / name

        return _where

    # The document catalog and its job queue live in the document store's
    # root, not the data folder (documents.ingestion).
    located["documents.db"] = _document_store("documents.db")
    located["documents-jobs-fallback.db"] = _document_store("documents-jobs-fallback.db")
    root = paths.data_dir(create=False)
    found: list[tuple[str, Path]] = []
    for name, rule in SPACE_RULES.items():
        if rule.kind != "row" or name in _OWN_CODE:
            continue
        if "*" in name:
            if "/" in name:
                continue
            found.extend((name, p) for p in sorted(root.glob(name)) if p.is_file())
            continue
        where = Path(located[name]()) if name in located else root / name
        if where.is_file():
            found.append((name, where))
    return found


# ── what belongs to the space ───────────────────────────────────────────


@dataclass
class _Context:
    space: str
    ids: dict[str, list[str]] = field(default_factory=dict)


#: The ids each store gives the walk (``_context``): ``key`` -> (the table,
#: the statement that reads the space's ids from it). The rows of other
#: tables are found by them (``TABLE_RULES`` ``ids``), so a store here is
#: erased after the stores whose rows hang from it (:func:`_erase_order`).
_ID_SOURCES: dict[str, list[tuple[str, str, str]]] = {
    "memory_state.db": [
        ("summaries", "memory_summaries", "SELECT id FROM memory_summaries WHERE tenant_id = ?"),
        ("memory_rows", "episodes", "SELECT id FROM episodes WHERE tenant_id = ?"),
        ("memory_rows", "beliefs", "SELECT id FROM beliefs WHERE tenant_id = ?"),
    ],
    "memory_ops.db": [
        ("commitments", "commitments", "SELECT commitment_id FROM commitments WHERE tenant_id = ?"),
    ],
    "cron.db": [("jobs", "cron_jobs", "SELECT job_id FROM cron_jobs WHERE tenant_id = ?")],
    "swarm_tasks.db": [
        ("swarm_tasks", "swarm_tasks",
         "SELECT id FROM swarm_tasks WHERE json_extract(metadata, '$.tenant_id') = ?"),
    ],
    "knowledge.db": [
        ("libraries", "knowledge_libraries", "SELECT id FROM knowledge_libraries WHERE tenant_id = ?"),
    ],
}

#: The store of the thread records (``spaces.threads``): every row found by
#: its thread, and every chat's state in the settings, is found by the
#: threads it lists, so it is erased last of the rows.
_THREAD_RECORDS = "thread_scopes.db"


def _marked_libraries(path: Path, space: str) -> list[str]:
    """The space's libraries named by the rows that hang from them, whose own
    row may be gone: an erase deletes the libraries first, and one that
    stopped then and was run again found none, and left their rows. Each
    library id carries its space's mark (``knowledge.library_of_space``)."""
    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.stores.knowledge import library_of_space

    found: set[str] = set()
    with closing(connect_read_only(path)) as conn:
        for table, _virtual in _tables(conn):
            if table == "knowledge_libraries" or "library_id" not in _columns(conn, table):
                continue
            found |= {str(row[0]) for row in conn.execute(f'SELECT DISTINCT "library_id" FROM "{table}"')
                      if row[0] and library_of_space(str(row[0]), space)}
    return sorted(found)


def _space_chats(space: str) -> tuple[list[str], list[str]]:
    """The chat-app chats whose rows are the space's (``<platform>:<chat>``)
    and the chat-app accounts whose messages are (``<platform>:<user>``).

    A personal space's: its person's direct chats and accounts, linked now
    or unlinked (what still waits for an unlinked or deleted person's chat,
    S3-07, ``identity.retire_links``). Any space's: every group a member
    bound to it (S3-03). A direct chat working in a shared space is its
    person's: its rows go with their personal space. Blocking (the identity
    store and the settings)."""
    from kazma_core.spaces import chat_apps, chat_links, identity

    registry = identity.read_registry()
    person = str(((registry.get("spaces") or {}).get(space) or {}).get("personal_of") or "")
    chats: set[str] = set(chat_apps.groups_bound_to(space))
    senders: set[str] = set()
    if person:
        for link in [*(registry.get("links") or ()), *(registry.get("unlinked") or ())]:
            if isinstance(link, dict) and link.get("account") == person:
                chats |= chat_links.chats_of_link(link)
                if link.get("platform") and link.get("user_id"):
                    senders.add(f"{link['platform']}:{link['user_id']}")
    return sorted(chats), sorted(senders)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _tables(conn: sqlite3.Connection) -> list[tuple[str, bool]]:
    """``(table, is an FTS5 virtual table)`` of a database, its FTS shadow
    tables left out."""
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
    virtual = {name for name, sql in rows if sql and "VIRTUAL TABLE" in sql.upper() and "FTS5" in sql.upper()}
    out = []
    for name, _sql in rows:
        if name.startswith("sqlite_"):
            continue
        if any(name == base + suffix for base in virtual for suffix in _FTS_SHADOWS):
            continue
        out.append((name, name in virtual))
    return out


def _select(conn: sqlite3.Connection, table: str, sql: str, params: tuple[Any, ...]) -> list[str]:
    """The ids *sql* finds; none when *table* is not in this database. A
    query that fails on a table that is there raises: read as "none", the
    rows hanging from it would be left behind by an erase."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        return []
    return [str(row[0]) for row in conn.execute(sql, params)]


def _context(space: str, stores: list[tuple[str, Path]], parts: list[_PgPart] | None = None) -> _Context:
    """The ids rows of other tables are found by, read before any delete:
    from the SQLite *stores*, and from the Postgres *parts* (None: this
    install's, :func:`_pg_parts`)."""
    ctx = _Context(space=space)
    for key in ("threads", "summaries", "memory_rows", "commitments", "jobs", "swarm_tasks", "libraries"):
        ctx.ids[key] = []
    from kazma_core.spaces import threads

    own, listed = threads.space_threads(space)
    ctx.ids["threads"] = list(listed) if own else []
    ctx.ids["chats"], ctx.ids["chat_senders"] = _space_chats(space)
    for name, path in stores:
        for key, table, sql in _ID_SOURCES.get(name, []):
            from kazma_core.db.sqlite_session import connect_read_only
            with closing(connect_read_only(path)) as conn:
                ctx.ids[key].extend(_select(conn, table, sql, (space,)))
        if name == "knowledge.db":
            ctx.ids["libraries"] = sorted({*ctx.ids["libraries"], *_marked_libraries(path, space)})
    # A Postgres install keeps the swarm's tasks there: the rows that hang
    # from a task (its pipeline log) are found by those ids too.
    for part in _pg_parts() if parts is None else parts:
        for key, (table, column) in _PG_PARENTS.items():
            if table in part.tables:
                ctx.ids[key].extend(_pg_ids(part, table, column, ctx))
    return ctx


def _where(rule: TableRule, ctx: _Context) -> list[tuple[str, tuple[Any, ...]]]:
    """WHERE clauses (with parameters) that find the space's rows; several
    when a list of ids is long. None of them for ``keep`` and ``follows``."""
    if rule.how == "column":
        return [(f'"{rule.column}" = ?', (ctx.space,))]
    if rule.how == "json":
        return [(f"json_extract(\"{rule.column}\", '{rule.path}') = ?", (ctx.space,))]
    if rule.how in ("thread", "ids"):
        column = "thread_id" if rule.how == "thread" else rule.column
        values = ctx.ids["threads" if rule.how == "thread" else rule.ids]
        return [
            (f'"{column}" IN ({", ".join("?" * len(part))})', tuple(part))
            for part in (values[i:i + _CHUNK] for i in range(0, len(values), _CHUNK))
        ]
    if rule.how == "chat":
        return _chat_where(rule, ctx)
    return []


def _chat_where(rule: TableRule, ctx: _Context) -> list[tuple[str, tuple[Any, ...]]]:
    """One WHERE for a chat-app store's row (``chat``): its chat is one of
    the space's, its sender one of the space's person's, or the reply names
    the space's work. One clause, so a row it finds three ways is counted
    once; a space has a few chats, never thousands."""
    terms: list[str] = []
    params: list[Any] = []
    for expression, values in ((rule.column, ctx.ids.get("chats") or []),
                               (rule.sender and f'"{rule.sender}"', ctx.ids.get("chat_senders") or [])):
        if expression and values:
            terms.append(f'({expression}) IN ({", ".join("?" * len(values))})')
            params += values
    if rule.stamp:
        terms.append(f"(CASE WHEN json_valid(\"{rule.stamp}\") THEN json_extract(\"{rule.stamp}\", ?) END) = ?")
        params += [rule.path, ctx.space]
    return [(" OR ".join(terms), tuple(params))] if terms else []


@dataclass
class _Found:
    store: str
    #: The SQLite file; None for a Postgres table (:attr:`part`).
    path: Path | None
    table: str
    rule: TableRule
    rows: int = 0
    #: The Postgres database the table is in; None for a SQLite table.
    part: _PgPart | None = None
    #: A Postgres table's columns, as the walk read them.
    columns: frozenset[str] = frozenset()


def _walk(space: str, earlier: _Context | None = None) -> tuple[_Context, list[_Found]]:
    """Every table of every row store, and of every Postgres database Kazma
    keeps a space's rows in (:func:`_pg_parts`), its rule and how many of the
    space's rows it holds. Raises ``unknown_table`` for a table with no rule.

    *earlier*: the ids a walk before a delete found, kept: a deleted library
    is no longer in its table, and the rows that name it must still be found."""
    stores = store_paths()
    parts = _pg_parts()
    ctx = _context(space, stores, parts)
    if earlier is not None:
        for key, values in earlier.ids.items():
            ctx.ids[key] = sorted(set(ctx.ids.get(key, [])) | set(values))
    found: list[_Found] = []
    for name, path in stores:
        from kazma_core.db.sqlite_session import connect_read_only
        with closing(connect_read_only(path)) as conn:
            for table, virtual in _tables(conn):
                rule = _table_rule(name, table, _columns(conn, table), virtual_fts=virtual)
                if rule is None:
                    raise SpaceDataRefused(
                        "unknown_table", 500,
                        f"The table {table!r} of {name} does not say how a space's rows are found.")
                item = _Found(name, path, table, rule)
                for clause, params in _where(rule, ctx):
                    item.rows += conn.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE {clause}', params).fetchone()[0]
                found.append(item)
    for part in parts:
        found.extend(_pg_found(part, ctx))
    return ctx, found


# ── Kazma's Postgres ────────────────────────────────────────────────────

#: Each table of ``db.pg_backup.KAZMA_PG_TABLES`` that holds no space's rows
#: for the walk to find by a rule, and why. Every other table is found by its
#: rule in ``db.row_security.RULES`` (a space's: its space column, or a field
#: of its JSON), the rule the second lock puts on it: one answer to whose row
#: it is. ``tests/test_space_data_postgres.py`` holds every table of the list
#: to one of the two.
PG_KEPT: dict[str, str] = {
    "checkpoint_migrations": "LangGraph's schema version: the install's",
    "kazma_settings": "the settings: a space's keys are read and erased through the settings store's own "
                      "code (space_settings), so no cache serves a deleted value",
    "kazma_swarm_worker_metrics": "counts per worker; workers are the install's",
    "kazma_platform_users": "the install's sign-ins of before Spaces: no code reads or writes it",
    "kazma_web_sessions": "no code reads or writes it",
    "document_intake_mutex": "the intake admission's one lock row: no words",
}

#: The memory copy's own tables, where memory's state is a database of its own.
_MIRROR_TABLES = ("kazma_episodes", "kazma_beliefs")

#: The ids :func:`_context` reads from a Postgres table: ``key`` -> (the
#: table, its id column). The swarm's tasks are there on a Postgres install,
#: and a task's pipeline log hangs from its id (``TABLE_RULES``).
_PG_PARENTS: dict[str, tuple[str, str]] = {"swarm_tasks": ("kazma_swarm_tasks", "id")}

#: Said when a Postgres database the space's rows are in cannot be read.
_DATABASE_AWAY = "Kazma's database cannot be reached right now. Try again in a few minutes."


@dataclass(frozen=True)
class _PgPart:
    """One Postgres database a space's rows are in: Kazma's own (*dsn* empty,
    through its pool), or memory's copy or pgvector's at an address of their
    own. *name* is the store the count and the export say."""

    name: str
    tables: tuple[str, ...]
    dsn: str = ""


def _pg_errors() -> tuple[type[BaseException], ...]:
    """What reaching a Postgres database can fail with: the driver's errors,
    a pool that is not there or did not open (``RuntimeError``), the network,
    a driver that is not installed."""
    try:
        import psycopg
    except ImportError:
        return (RuntimeError, OSError, ImportError)
    return (psycopg.Error, RuntimeError, OSError, ImportError)


def _own_database(dsn: str) -> bool:
    """Whether *dsn* reaches Kazma's own database (its pool walks it then).
    Refused when that cannot be told now: the walk would read it twice, or
    not at all."""
    from kazma_core.db.availability import kazma_database

    answer = kazma_database(dsn)
    if answer is None:
        raise SpaceDataRefused("database_unavailable", 503, _DATABASE_AWAY)
    return answer


def _pg_parts() -> list[_PgPart]:
    """The Postgres databases this install keeps a space's rows in: Kazma's
    own when it is the backend; memory's copy and pgvector's table, in it or
    at an address of their own. None on an install with no Postgres."""
    from kazma_core.db.backend import is_postgres
    from kazma_core.db.pg_backup import KAZMA_PG_TABLES
    from kazma_core.memory.backends import get_backends_cfg, pgvector_table
    from kazma_core.memory.state_backend import mirrors_to_postgres

    cfg = get_backends_cfg()
    shared = is_postgres()
    own: list[str] = list(KAZMA_PG_TABLES) if shared else []
    elsewhere: list[_PgPart] = []
    if mirrors_to_postgres(cfg):
        url = str((cfg.get("state") or {}).get("url") or "").strip()
        if not (shared and _own_database(url)):
            elsewhere.append(_PgPart("postgres-memory", _MIRROR_TABLES, url))
    vectors = pgvector_table(cfg)
    if vectors:
        url = str((cfg.get("vector") or {}).get("url") or "").strip()
        if shared and _own_database(url):
            own.append(vectors)
        else:
            elsewhere.append(_PgPart("postgres-vectors", (vectors,), url))
    return ([_PgPart("postgres", tuple(own))] if own else []) + elsewhere


def _pg_run(part: _PgPart, work: Callable[[Any], Any]) -> Any:
    """*work* on one connection to *part*'s database, in one transaction
    (committed when *work* returns), as the tables' owner: the walk finds a
    space's rows by its own WHERE, and the space role may not delete an
    append-only table's rows. A database that cannot be reached refuses,
    with nothing changed there."""
    from kazma_core.spaces.row_work import install_statements

    try:
        with install_statements("one space's count, export or erase, by its own WHERE, as the tables' owner"):
            if not part.dsn:
                from kazma_core.db.pg_helpers import get_pool

                with get_pool().connection() as conn:
                    done = work(conn)
                    conn.commit()
                    return done
            import psycopg

            with psycopg.connect(part.dsn, connect_timeout=10) as conn:
                done = work(conn)
                conn.commit()
                return done
    except _pg_errors() as exc:
        logger.warning("[spaces] Postgres (%s) could not be read for a space's data", part.name, exc_info=True)
        raise SpaceDataRefused("database_unavailable", 503, _DATABASE_AWAY) from exc


def _pg_table_rule(table: str, columns: set[str] | frozenset[str], rules: dict[str, Any]) -> TableRule | None:
    """How a space's rows of a Postgres *table* are found: kept
    (:data:`PG_KEPT`), else by its space rule in *rules*
    (``row_security.rules``) -- a column, or a field of a JSON column -- else,
    when the table has no such column (a checkpoint table the second lock
    has not reached), by its thread. None when it says none of these."""
    if table in PG_KEPT:
        return _keep(PG_KEPT[table])
    rule = rules.get(table)
    if rule is None or rule.kind != "space":
        return None
    column, arrow, key = (part.strip() for part in rule.space.partition("->>"))
    if column in columns:
        return _json(column, key.strip("'")) if arrow else TableRule("column", column=column)
    return TableRule("thread") if "thread_id" in columns else None


def _pg_where(item: _Found, ctx: _Context) -> tuple[str, tuple[Any, ...]] | None:
    """One WHERE (with its parameters) that finds the space's rows of a
    Postgres table; None for a kept one. A table with a thread column is also
    found by the space's threads: a row written before its space column was
    there carries none, and a thread is one space's only."""
    rule = item.rule
    clauses: list[str] = []
    params: list[Any] = []
    if rule.how == "column":
        clauses.append(f'"{rule.column}" = %s')
        params.append(ctx.space)
    elif rule.how == "json":
        clauses.append(f'"{rule.column}" ->> %s = %s')
        params += [rule.path, ctx.space]
    elif rule.how != "thread":
        return None
    if "thread_id" in item.columns and ctx.ids["threads"]:
        clauses.append('"thread_id" = ANY(%s)')
        params.append(list(ctx.ids["threads"]))
    if not clauses:
        return None
    return " OR ".join(f"({clause})" for clause in clauses), tuple(params)


def _pg_ids(part: _PgPart, table: str, column: str, ctx: _Context) -> list[str]:
    """The *column* of the space's rows of one Postgres *table* (found by its
    rule), none when the table is not there."""
    from kazma_core.db import row_security

    def _work(conn: Any) -> list[str]:
        from psycopg.rows import dict_row

        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT column_name::text AS name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = %s", (table,))
            columns = frozenset(str(row["name"]) for row in cur.fetchall())
            rule = _pg_table_rule(table, columns, row_security.RULES) if columns else None
            where = _pg_where(_Found(part.name, None, table, rule, part=part, columns=columns), ctx) if rule else None
            if where is None:
                return []
            cur.execute(f'SELECT "{column}"::text AS id FROM public."{table}" WHERE {where[0]}', where[1])  # nosec B608 - names from the rules, values as parameters
            return [str(row["id"]) for row in cur.fetchall()]

    return list(_pg_run(part, _work))


def _pg_found(part: _PgPart, ctx: _Context) -> list[_Found]:
    """Each of *part*'s tables there is, its rule and how many of the space's
    rows it holds."""
    from kazma_core.db import row_security

    rules = row_security.rules(next((t for t in part.tables if t not in row_security.RULES), None))

    def _work(conn: Any) -> list[_Found]:
        from psycopg.rows import dict_row

        out: list[_Found] = []
        with conn.cursor(row_factory=dict_row) as cur:
            for table in part.tables:
                cur.execute("SELECT pg_catalog.to_regclass(%s) IS NOT NULL AS here", (f'public."{table}"',))
                if not cur.fetchone()["here"]:
                    continue
                cur.execute("SELECT column_name::text AS name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = %s", (table,))
                columns = frozenset(str(row["name"]) for row in cur.fetchall())
                rule = _pg_table_rule(table, columns, rules)
                if rule is None:
                    raise SpaceDataRefused(
                        "unknown_table", 500,
                        f"The table {table!r} of Kazma's Postgres does not say how a space's rows are found.")
                item = _Found(part.name, None, table, rule, part=part, columns=columns)
                where = _pg_where(item, ctx)
                if where is not None:
                    cur.execute(f'SELECT count(*) AS n FROM public."{table}" WHERE {where[0]}', where[1])  # nosec B608 - names from the rules, values as parameters
                    item.rows = int(cur.fetchone()["n"])
                out.append(item)
        return out

    return _pg_run(part, _work)


def _pg_rows(item: _Found, ctx: _Context) -> list[dict[str, Any]]:
    """The space's rows of one Postgres table."""
    where = _pg_where(item, ctx)
    if where is None or item.part is None:
        return []

    def _work(conn: Any) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f'SELECT * FROM public."{item.table}" WHERE {where[0]}', where[1])  # nosec B608 - names from the rules, values as parameters
            return [{key: _jsonable(value) for key, value in row.items()} for row in cur.fetchall()]

    return _pg_run(item.part, _work)


def _pg_erase(items: list[_Found], ctx: _Context) -> int:
    """Delete the space's rows of one database's tables, in one transaction.
    The document audit's guard lets a delete through only in a transaction
    that says so (``kazma_document_audit_guard``): the erase is the one
    deliberate removal of a space's rows, and the setting ends with it."""
    part = items[0].part
    if part is None:
        return 0

    def _work(conn: Any) -> int:
        gone = 0
        with conn.cursor() as cur:
            cur.execute("SELECT pg_catalog.set_config('kazma.document_audit_prune', 'on', true)")
            for item in items:
                where = _pg_where(item, ctx)
                if where is not None:
                    cur.execute(f'DELETE FROM public."{item.table}" WHERE {where[0]}', where[1])  # nosec B608 - names from the rules, values as parameters
                    gone += max(cur.rowcount, 0)
        return gone

    return int(_pg_run(part, _work))


# ── memory's Neo4j copy ─────────────────────────────────────────────────

#: Said when memory's Neo4j copy cannot be reached or cleared.
_GRAPH_AWAY = "Memory's graph (Neo4j) cannot be reached, so the space's facts there are not deleted yet. Try again."


def _graph_copy() -> Any | None:
    """Memory's Neo4j copy when one is configured (``neo4j_target``), else
    None. Refused while it cannot be reached, or its driver is missing: an
    erase would leave the space's facts there."""
    from kazma_core.memory.graph_backend import neo4j_target

    neo, state, _target = neo4j_target()
    if state in ("not_configured", "needs_url"):
        return None
    if neo is None or not neo.reachable()[0]:
        raise SpaceDataRefused("graph_unavailable", 503, _GRAPH_AWAY)
    return neo


def _erase_graph(space: str) -> int:
    """Delete the space's edges from memory's Neo4j copy, and the nodes they
    leave alone (``clear_tenant_edges``: this install's and Kazma's), then
    read the copy again: an edge of Kazma's that is still there refuses."""
    from kazma_core.memory.graph_backend import GraphUnavailable, GraphWriteRefused, this_install

    neo = _graph_copy()
    if neo is None:
        return 0
    cleared = int(neo.clear_tenant_edges(tenant_id=space) or 0)
    mine = {None, "", this_install()}
    try:
        left = [edge for edge in neo.iter_tenant_edges(space) if edge.get("bid") and edge.get("install") in mine]
    except (GraphUnavailable, GraphWriteRefused) as exc:
        raise SpaceDataRefused("graph_unavailable", 503, _GRAPH_AWAY) from exc
    if left:
        logger.warning("[spaces] %d edges of space %s stay in Neo4j after the clear", len(left), space)
        raise SpaceDataRefused("graph_unavailable", 503, _GRAPH_AWAY)
    return cleared


# ── memory's remote vector index ────────────────────────────────────────

#: Said when memory's remote vector index cannot be reached or cleared.
_VECTORS_AWAY = ("Memory's vector index cannot be reached, so the space's vectors there are not deleted yet. "
                 "Try again.")


def _remote_vectors() -> Any | None:
    """Memory's remote vector index when it holds the space's vectors and is
    no Postgres table (pgvector's is walked with Kazma's Postgres,
    :func:`_pg_parts`): Qdrant. None when vectors are local only.

    Refused while it cannot be reached, and when it is an index the walk
    cannot find a space's points in: an erase would answer done over the
    space's vectors (2026-12: a Qdrant index was neither erased nor
    refused). Blocking (one probe)."""
    from kazma_core.memory.backends import get_remote_vector_backend

    remote = get_remote_vector_backend()
    if remote is None or getattr(remote, "name", "") == "pgvector":
        return None
    if not callable(getattr(remote, "tenant_points", None)) or not callable(getattr(remote, "erase_tenant", None)):
        raise SpaceDataRefused(
            "vectors_unknown", 500,
            f"Memory's vector index ({getattr(remote, 'name', '?')}) does not say how a space's vectors are found.")
    if remote.probe(force=True) != "reachable":
        raise SpaceDataRefused("vectors_unavailable", 503, _VECTORS_AWAY)
    return remote


def _vector_points(space: str) -> int:
    """How many of the space's vectors memory's remote index holds (0 with
    none); refused when it cannot say."""
    remote = _remote_vectors()
    if remote is None:
        return 0
    try:
        return int(remote.tenant_points(space))
    except (RuntimeError, OSError, ValueError) as exc:
        logger.warning("[spaces] memory's vector index could not count a space's vectors", exc_info=True)
        raise SpaceDataRefused("vectors_unavailable", 503, _VECTORS_AWAY) from exc


def _erase_vectors(space: str) -> int:
    """Delete the space's vectors from memory's remote index by its space,
    then count them again: one that stays refuses, and the erase is run
    again."""
    remote = _remote_vectors()
    if remote is None:
        return 0
    try:
        gone = int(remote.erase_tenant(space))
        left = int(remote.tenant_points(space))
    except (RuntimeError, OSError, ValueError) as exc:
        logger.warning("[spaces] memory's vector index could not erase a space's vectors", exc_info=True)
        raise SpaceDataRefused("vectors_unavailable", 503, _VECTORS_AWAY) from exc
    if left:
        logger.warning("[spaces] %d vectors of space %s stay in memory's vector index", left, space)
        raise SpaceDataRefused("vectors_unavailable", 503, _VECTORS_AWAY)
    return gone


# ── settings and secrets ────────────────────────────────────────────────

#: Chat-state keys that name their chat's thread (settings_scope SPACE rules).
_CHAT_STATE_PREFIXES = (
    "active_thread.", "session.", "long_task.", "yolo.", "plan_mode.", "hitl_grant.",
    "task_grant.", "path_grant.", "path_grant_index.", "hitl.last_stale_notice.",
)
#: Settings that hold every space's entry in one mapping.
_BY_SPACE_MAPPINGS = (("email.accounts_by_space", ()), ("self_improvement.space_evolution", ("spaces",)))
#: Settings whose row records the space it belongs to (``"space"`` in the
#: stored value): a swarm request's shared approval (S1-15) names its space,
#: its asker, the tool and the arguments' hash.
_SPACE_RECORDING_PREFIXES = ("swarm.approval.",)


def _is_chat_state(key: str, threads: set[str]) -> bool:
    """Whether a settings key is the state of one of *threads*' chats. A
    standing approval names its chat and its person (``<thread>~<account>``,
    S2-06): the chat decides."""
    from kazma_core.safety.grant_holder import thread_of

    return bool(threads) and key.startswith(_CHAT_STATE_PREFIXES) and any(
        thread_of(part) in threads for part in key.split("."))


def forget_chat_state(thread_id: str) -> int:
    """Delete every settings key of one chat's state -- its grants, YOLO
    window, path grants, plan, ``/long`` record and season stamps: the chat
    ended. Returns how many. Blocking (settings)."""
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    keys = [key for group in store.get_all().values() for key in group if _is_chat_state(key, {thread_id})]
    for key in keys:
        if not store.delete(key):
            logger.warning("[spaces] a chat setting was not removed")
    _refresh_copy(store)
    return len(keys)


def _refresh_copy(store: Any) -> None:
    from kazma_core.settings_snapshot import write_snapshot

    write_snapshot(store, existing_only=True)


def space_settings(space: str, threads: list[str]) -> dict[str, dict[str, Any]]:
    """The space's settings as they are stored: ``{key: {"category": ...,
    "value": ...}}``, by key.

    Its own keys (``tenant.<id>.``), its chats' state (a key that names one of
    *threads*), the rows that record it (``_SPACE_RECORDING_PREFIXES``) and
    its entry of each mapping kept by space (the value ``{space: entry}``).
    Read from the settings store's own listing, never through its resolving
    ``get``: a ``vault://`` pointer stays a pointer, and no secret is read.
    The one read of a space's settings for its count, its export, its erase
    and its move (2026-12: the export read each key through ``get``, and the
    token of an account a member connected was written into ``settings.json``
    in plain text, for the space's owner to download). Blocking."""
    from kazma_core.config_store import get_config_store

    wanted = set(threads)
    mappings = dict(_BY_SPACE_MAPPINGS)
    found: dict[str, dict[str, Any]] = {}
    for category, group in get_config_store().get_all().items():
        for key, value in group.items():
            if key in mappings:
                holder = value
                for step in mappings[key]:
                    holder = holder.get(step) if isinstance(holder, dict) else None
                if isinstance(holder, dict) and space in holder:
                    found[key] = {"category": category, "value": {space: holder[space]}}
            elif (key.startswith(f"tenant.{space}.") or _is_chat_state(key, wanted)
                  or (key.startswith(_SPACE_RECORDING_PREFIXES) and isinstance(value, dict)
                      and str(value.get("space") or "") == space)):
                found[key] = {"category": category, "value": value}
    return dict(sorted(found.items()))


def _settings_keys(space: str, threads: list[str]) -> list[str]:
    """The settings keys of the space but its mapping entries
    (:func:`space_settings`)."""
    mappings = dict(_BY_SPACE_MAPPINGS)
    return [key for key in space_settings(space, threads) if key not in mappings]


def _mapping_entries(space: str) -> list[str]:
    """The mappings kept by space that hold an entry of the space."""
    mappings = dict(_BY_SPACE_MAPPINGS)
    return [key for key in space_settings(space, []) if key in mappings]


def _withheld(value: Any, key: str = "") -> Any:
    """*value* with each secret in it written as ``{"secret": true}``: a
    ``vault://`` pointer, and a text kept under a secret's name (one the
    vault was not there to take). *key* is where *value* is, for the name."""
    from kazma_core.config_store import is_sensitive_config_key, is_vault_ref

    if isinstance(value, str):
        return {"secret": True} if is_vault_ref(value) or (key and is_sensitive_config_key(key)) else value
    if isinstance(value, dict):
        return {name: _withheld(inner, f"{key}.{name}" if key else str(name)) for name, inner in value.items()}
    if isinstance(value, list):
        return [_withheld(inner, key) for inner in value]
    return value


def _vault_rows(space: str) -> list[tuple[str, str | None]]:
    """``(name, tenant)`` of every secret of the space."""
    from kazma_core import paths

    path = Path(paths.vault_db_path())
    if not path.is_file():
        return []
    from kazma_core.security.vault import space_name_prefixes

    prefixes = space_name_prefixes(space)
    named = " OR ".join("substr(name, 1, ?) = ?" for _ in prefixes)
    params: list[Any] = [space]
    for prefix in prefixes:
        params += [len(prefix), prefix]
    from kazma_core.db.sqlite_session import connect_read_only
    with closing(connect_read_only(path)) as conn:
        return [(str(name), tenant) for name, tenant in conn.execute(
            f"SELECT name, tenant_id FROM secrets WHERE tenant_id = ? OR {named}",  # nosec B608 - only ? placeholders are joined into the statement
            params)]


def _vault_keys(space: str) -> int:
    """How many keys the vault holds for the space (S1-26): they go with it."""
    from kazma_core import paths

    path = Path(paths.vault_db_path())
    if not path.is_file():
        return 0
    from kazma_core.db.sqlite_session import connect_read_only
    with closing(connect_read_only(path)) as conn:
        try:
            return int(conn.execute(
                "SELECT COUNT(*) FROM space_keys WHERE space_id = ?", (space,)).fetchone()[0])
        except sqlite3.OperationalError:  # a vault file from before the table
            return 0


_SPACE_TABLES = ("workspaces", "bookmarks")


def _settings_rows(space: str, table: str) -> list[dict[str, Any]]:
    """The space-stamped tables sharing the settings database."""
    from kazma_core import paths
    from kazma_core.db.sqlite_session import connect_read_only

    if table not in _SPACE_TABLES:
        raise ValueError(table)
    path = Path(paths.settings_db())
    if not path.is_file():
        return []
    with closing(connect_read_only(path)) as conn:
        conn.row_factory = sqlite3.Row
        if "space_id" not in _columns(conn, table):
            return []
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE space_id = ?", (space,))]


def _erase_settings_rows(space: str, table: str) -> int:
    from kazma_core import paths

    if not _settings_rows(space, table):
        return 0
    with closing(sqlite3.connect(paths.settings_db(), timeout=30)) as conn:
        with conn:
            return conn.execute(f"DELETE FROM {table} WHERE space_id = ?", (space,)).rowcount


# ── files ───────────────────────────────────────────────────────────────


def _folder_places(space: str) -> list[Path]:
    """Where the space's own files and its document files are kept, there or
    not."""
    from kazma_core.spaces import files as space_files

    out = [space_files.space_dir(space)]
    try:
        from kazma_core.documents import storage
        from kazma_core.documents.config import get_document_storage_root

        relative = storage.space_folder(space)
        if relative:
            out.append(Path(get_document_storage_root()) / relative)
    except (ImportError, OSError, ValueError):
        logger.warning("[spaces] the document store's folder of a space could not be found", exc_info=True)
    return out


def _personal_photo(space: str) -> Path | None:
    """The profile photo of the person whose personal space *space* is, when
    there is one (``spaces.photos``)."""
    from kazma_core.spaces import identity, photos

    person = str((identity.read_registry()["spaces"].get(space) or {}).get("personal_of") or "")
    if not person:
        return None
    path = photos.photo_path(person)
    return path if path.is_file() else None


def _personal_account(space: str) -> dict[str, Any] | None:
    """What the account of the person whose personal space *space* is says of
    them, for their export: their names, their email and when it was proved,
    their language, their gender and when the account was made. Never how
    they sign in."""
    from kazma_core.spaces import identity

    registry = identity.read_registry()
    person = str((registry["spaces"].get(space) or {}).get("personal_of") or "")
    account = registry["accounts"].get(person)
    if not account:
        return None
    return {key: account.get(key) or "" for key in _ACCOUNT_SAYS}


#: The fields of a person's account their export carries.
_ACCOUNT_SAYS = ("name", "display_name", "email", "email_proved_at", "language", "gender", "created_at")


def _folders(space: str) -> list[Path]:
    return [p for p in _folder_places(space) if p.exists()]


def _file_count(folders: list[Path]) -> int:
    from kazma_core.spaces.files import own_files

    return sum(1 for folder in folders for _path in own_files(folder, unreadable=[]))


# ── the checks ──────────────────────────────────────────────────────────


def _checked(space: str) -> dict[str, Any]:
    """The space's registry entry, after the refusals every call shares."""
    from kazma_core.spaces import identity

    if not valid_space_id(space):
        raise SpaceDataRefused("no_such_space", 404, "There is no such space.")
    if space == OWNER_SPACE_ID:
        raise SpaceDataRefused(
            "owners_space", 409, "The owner's personal space holds the install's own data; it is backed up "
            "with the install, never exported or erased on its own.")
    found = identity.read_registry()["spaces"].get(space)
    if found is None:
        raise SpaceDataRefused("no_such_space", 404, "There is no such space.")
    return found


# ── count ───────────────────────────────────────────────────────────────


def count_space(space: str) -> dict[str, Any]:
    """How much the space holds, store by store: rows, settings, secrets and
    files. Numbers only, never a word of what they hold."""
    _checked(space)
    ctx, found = _walk(space)
    stores: dict[str, int] = {}
    for item in found:
        if item.rows:
            stores[item.store] = stores.get(item.store, 0) + item.rows
    folders = _folders(space)
    return {
        "space": space,
        "stores": stores,
        "rows": sum(stores.values()),
        "settings": len(space_settings(space, ctx.ids["threads"])),
        # Made from its rows, so not counted with them: a remote index's
        # points of the space (Qdrant; pgvector's are a Postgres table above).
        "vectors": _vector_points(space),
        "secrets": len(_vault_rows(space)),
        **{table: len(_settings_rows(space, table)) for table in _SPACE_TABLES},
        "files": _file_count(folders),
        "libraries": len(ctx.ids["libraries"]),
        "chats": len(ctx.ids["threads"]),
    }


# ── export ──────────────────────────────────────────────────────────────


def _jsonable(value: Any) -> Any:
    if isinstance(value, bytes | memoryview):  # Postgres gives a bytea as a memoryview
        return {"base64": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def _rows(item: _Found, ctx: _Context) -> Iterator[dict[str, Any]]:
    if item.path is None:
        yield from _pg_rows(item, ctx)
        return
    from kazma_core.db.sqlite_session import connect_read_only
    with closing(connect_read_only(item.path)) as conn:
        conn.row_factory = sqlite3.Row
        for clause, params in _where(item.rule, ctx):
            for row in conn.execute(f'SELECT * FROM "{item.table}" WHERE {clause}', params):
                yield {key: _jsonable(row[key]) for key in row.keys()}


def export_space(space: str, target: Path, *, password: str | None = None) -> dict[str, Any]:
    """Write the space to the zip *target*: every store's rows of the space
    (``stores/<store>/<table>.jsonl``; a Postgres database's under
    ``stores/postgres/``), its settings as stored (``settings.json``, each
    secret in them as ``{"secret": true}``), the names of its secrets
    (``secrets.json``: never a value), its files (``files/...``), a
    personal space's account (``account.json``: its person's names and email)
    and ``manifest.json`` with the counts. Returns the manifest.

    With *password* the zip is sealed with it (``security.sealed_zip``):
    the plain zip is written beside *target* and removed once sealed."""
    _checked(space)
    if password is not None:
        from kazma_core.security.sealed_zip import seal

        plain = target.with_name(target.name + ".plain")
        try:
            manifest = export_space(space, plain)
            seal(plain, target, password)
        finally:
            plain.unlink(missing_ok=True)
        return manifest
    from kazma_core.spaces import file_moves

    if not file_moves.quiet(space) or file_moves.holds(space):  # a file being moved is where it belongs first
        raise SpaceDataRefused("files_moving", 503, _FILES_MOVING)
    ctx, found = _walk(space)
    from kazma_core.spaces.files import own_files

    manifest: dict[str, Any] = {"space": space, "made_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "tables": {}, "files": 0}
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for item in found:
            if not item.rows:
                continue
            lines = [json.dumps(row, ensure_ascii=False, default=str) for row in _rows(item, ctx)]
            folder = item.path.name if item.path is not None and "*" in item.store else item.store
            name = f"stores/{folder}/{item.table}.jsonl"
            zipped.writestr(name, "\n".join(lines) + "\n")
            manifest["tables"][f"{folder}:{item.table}"] = len(lines)
        settings = {key: _withheld(held["value"], key)
                    for key, held in space_settings(space, ctx.ids["threads"]).items()}
        zipped.writestr("settings.json", json.dumps(settings, ensure_ascii=False, indent=1, default=str))
        for table in _SPACE_TABLES:
            zipped.writestr(f"{table}.json", json.dumps(_settings_rows(space, table), indent=1, default=str))
        zipped.writestr("secrets.json", json.dumps(
            [{"name": name, "space": tenant or ""} for name, tenant in _vault_rows(space)], indent=1))
        for folder in _folders(space):
            for path in own_files(folder):
                zipped.write(path, f"files/{folder.name}/{path.relative_to(folder).as_posix()}")
                manifest["files"] += 1
        # A personal space carries what its person's account says of them.
        account = _personal_account(space)
        if account is not None:
            zipped.writestr("account.json", json.dumps(account, ensure_ascii=False, indent=1))
        # A personal space carries its person's profile photo (UI note 7).
        photo = _personal_photo(space)
        if photo is not None:
            zipped.write(photo, "photo.webp")
            manifest["files"] += 1
        zipped.writestr("manifest.json", json.dumps(manifest, indent=1))
    partial.replace(target)
    logger.info("[spaces] space exported space=%s tables=%d files=%d", space,
                len(manifest["tables"]), manifest["files"])
    return manifest


# ── erase ───────────────────────────────────────────────────────────────


def _is_delete_guard(sql: str) -> bool:
    """Whether trigger *sql* refuses deletes: BEFORE DELETE, and it aborts."""
    words = " ".join(sql.upper().split())
    return " BEFORE DELETE ON " in f" {words} " and "RAISE(ABORT" in words.replace(" ", "")


def _lift_delete_guards(conn: sqlite3.Connection, tables: set[str]) -> list[str]:
    """Drop the triggers that refuse every delete from *tables* (an
    append-only table's guard: ``document_job_events_no_delete``), inside the
    erase's own transaction, and return their SQL to put them back before it
    commits. An erase is the one deliberate removal of a space's rows; a
    rollback brings the guards back with the rows. Only a BEFORE DELETE
    trigger that aborts is lifted: the index and outbox triggers that follow
    a delete still run."""
    lifted: list[str] = []
    for name, table, sql in conn.execute(
            "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'trigger'").fetchall():
        if table in tables and sql and _is_delete_guard(sql):
            conn.execute(f'DROP TRIGGER "{name}"')
            lifted.append(str(sql))
    return lifted


def _gives_ids(items: list[_Found]) -> int:
    """Where one database's rows go in the erase (:func:`_erase_order`): 2
    for the thread records, 1 for a database other tables' rows are found by
    (:data:`_ID_SOURCES`, :data:`_PG_PARENTS`), 0 for the rest."""
    store = items[0].store
    if store == _THREAD_RECORDS:
        return 2
    if store in _ID_SOURCES or any(item.table in {t for t, _c in _PG_PARENTS.values()} for item in items):
        return 1
    return 0


def _erase_order(found: list[_Found]) -> list[list[_Found]]:
    """The space's tables, one list per database, in the order the erase
    deletes them: first the databases whose rows are found by another's ids
    or by a thread, then those that give ids, the thread records last.

    An erase that stopped half way is run again, and finds the space's rows
    by the ids it reads then (2026-12: the thread records went first, so a
    second run found no threads, answered done, and left every row and every
    chat's setting found by a thread). In this order each id is read again
    until the last row found by it has gone."""
    by_db: dict[tuple[str, str], list[_Found]] = {}
    for item in found:
        key = ("pg", item.store) if item.path is None else ("sqlite", str(item.path))
        by_db.setdefault(key, []).append(item)
    return sorted(by_db.values(), key=_gives_ids)


def _erase_file(path: Path, items: list[_Found], ctx: _Context) -> int:
    """Delete the space's rows of one SQLite file, in one transaction."""
    with closing(sqlite3.connect(str(path), timeout=30)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        committed = False
        try:
            here = 0
            guards = _lift_delete_guards(conn, {item.table for item in items})
            for item in items:
                for clause, params in _where(item.rule, ctx):
                    here += conn.execute(f'DELETE FROM "{item.table}" WHERE {clause}', params).rowcount
            for sql in guards:
                conn.execute(sql)
            virtual = [table for table, is_fts in _tables(conn) if is_fts]
            if virtual and any(i.rows for i in items):
                from kazma_core.db.fts5_purge import purge_deleted_rows

                for table in virtual:
                    purge_deleted_rows(conn, table)
            conn.execute("COMMIT")
            committed = True
            return here
        finally:
            # One file's rows go together or not at all; an erase that
            # stopped is run again (the space stays closed meanwhile).
            if not committed:
                conn.execute("ROLLBACK")


def _erase_rows(found: list[_Found], ctx: _Context) -> int:
    """Delete the space's rows, each database's in one transaction, in
    :func:`_erase_order`."""
    erased = 0
    for items in _erase_order(found):
        path = items[0].path
        erased += _pg_erase(items, ctx) if path is None else _erase_file(path, items, ctx)
    return erased


def _erase_settings(space: str, threads: list[str]) -> int:
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    gone = 0
    for key in _settings_keys(space, threads):
        gone += int(bool(store.delete(key)))
    for key in _mapping_entries(space):
        inside = dict(_BY_SPACE_MAPPINGS)[key]

        def _drop(current: Any, inside: tuple[str, ...] = inside) -> Any:
            if not isinstance(current, dict):
                return current
            holder = current
            for step in inside:
                holder = holder.get(step) if isinstance(holder, dict) else None
            if isinstance(holder, dict):
                holder.pop(space, None)
            return current

        store.atomic_update(key, _drop)
        gone += 1
    _refresh_copy(store)
    return gone


def _erase_secrets(space: str) -> int:
    from kazma_core.security.vault import get_vault

    rows = _vault_rows(space)
    if not rows and not _vault_keys(space):
        return 0
    vault = get_vault()
    if vault is None:
        raise SpaceDataRefused("vault_unavailable", 503, "The vault cannot be opened; its secrets were not erased.")
    return vault.erase_space(space)


def _remove_folder(folder: Path) -> None:
    """*folder* goes, with everything in it. Windows deletes no read-only file
    (git's own objects are): the mark is taken off and the delete asked again.
    It stopped the erase there, with the space closed, at every try. Only a
    refused delete is asked again: anything else ``rmtree`` refuses (a link,
    which it answers with a check, never a delete) is raised."""

    def _writable_and_again(func: Any, target: str, exc: Any) -> None:
        error = exc if isinstance(exc, BaseException) else exc[1]  # onexc, or 3.11's onerror
        if func not in (os.unlink, os.rmdir) or not isinstance(error, PermissionError) or is_linked(target):
            raise error
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        func(target)

    if os.name != "nt":
        shutil.rmtree(folder)
    elif sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=_writable_and_again)
    else:
        shutil.rmtree(folder, onerror=_writable_and_again)


def erase_space(space: str, *, by: str, chats_gone: Callable[[], None] = lambda: None) -> dict[str, Any]:
    """Erase the space: its libraries (vectors and fetched pages too), every
    store's rows, its settings, its secrets and its files; then it leaves the
    identity store, recorded. A personal space is erased only once its person
    was deleted (``account_deleted_at``). *chats_gone*: the chat store's own
    end of it, before the space leaves the identity store -- one that fails
    leaves the space there, and the erase is run again. Returns the counts
    erased."""
    found_space = _checked(space)
    if found_space.get("personal_of") and not found_space.get("account_deleted_at"):
        raise SpaceDataRefused(
            "personal_space_lives", 409,
            "A personal space is erased once its person is deleted (People).")
    if _vault_rows(space) or _vault_keys(space):
        from kazma_core.security.vault import get_vault

        if get_vault() is None:  # refused before anything is changed
            raise SpaceDataRefused("vault_unavailable", 503, "The vault cannot be opened; nothing was erased.")
    # Each Postgres database and memory's Neo4j copy can be reached: refused
    # before anything is changed.
    for part in _pg_parts():
        _pg_run(part, lambda _conn: None)
    _graph_copy()
    _remote_vectors()
    from kazma_core.spaces import file_moves, people
    from kazma_core.spaces.files import moving_dir

    moving = moving_dir(space)
    places = [*_folder_places(space), *([] if is_linked(moving.parent) else [moving])]  # a link there is no one's
    if any(is_linked(place) for place in places):
        # What a link leads to is never deleted by its name, so its words
        # would stay: refused before anything is changed.
        raise SpaceDataRefused("folder_elsewhere", 409, "The space's folder is a link to another place; its files "
                                                        "would stay there. Nothing was erased.")
    # A file whose move out of it was cut off goes where it belongs first.
    if not file_moves.settled_before_erase(space):
        raise SpaceDataRefused("files_moving", 503, _FILES_MOVING)
    # Nobody new can start work in it: its members go first.
    people.close_space(space, by=by)
    if not file_moves.quiet(space):  # no file moves in or out from here on
        raise SpaceDataRefused("files_moving", 503, _FILES_MOVING)
    # What its chats run or wait for ends now, while its rows and thread
    # records still say whose each one is (kazma_ui.chat_runs_end): ended
    # after, a run was recorded in the owner's space with no title.
    try:
        from kazma_ui.chat_runs_end import end_space_runs
    except ImportError:  # no web app in this process: no chat turn runs here
        end_space_runs = None
    if end_space_runs is not None:
        end_space_runs(space)
    before, first = _walk(space)
    from kazma_core.stores.knowledge_lifecycle import delete_library

    from kazma_core.config_availability import _storage_failures
    from kazma_core.web_acquire.crawl_jobs import forget_space
    from kazma_core.web_acquire.result import AcquisitionError

    for library in before.ids["libraries"]:
        delete_library(library)
    # A retry can find no libraries. Sweep the space itself before retiring
    # its identity, including saved frontiers whose library no longer exists.
    try:
        forget_space(space)
    except (AcquisitionError, *_storage_failures()) as exc:
        raise SpaceDataRefused("crawls_remain", 503, "Saved crawls could not be erased. Retry the erase.") from exc
    ctx, found = _walk(space, before)
    # The rows the library delete took, then the rest. Its chats' settings
    # go before the thread records that find them (_erase_order): an erase
    # run again reads the threads again.
    by_library = sum(item.rows for item in first) - sum(item.rows for item in found)
    settings = _erase_settings(space, ctx.ids["threads"])
    erased = {
        "rows": by_library + _erase_rows(found, ctx),
        "graph": _erase_graph(space),
        "vectors": _erase_vectors(space),
        "settings": settings,
        "secrets": _erase_secrets(space),
        **{table: _erase_settings_rows(space, table) for table in _SPACE_TABLES},
        "libraries": len(ctx.ids["libraries"]),
        "files": 0,
    }
    for folder in places:
        if folder.exists():
            erased["files"] += _file_count([folder])
            try:
                _remove_folder(folder)
            except OSError as exc:
                logger.warning("[spaces] a folder of space %s could not be removed", space, exc_info=True)
                raise SpaceDataRefused("files_remain", 503, _FILES_REMAIN) from exc
    if any(os.path.lexists(place) for place in places):
        raise SpaceDataRefused("files_remain", 503, _FILES_REMAIN)
    # The deleted person's photo, if their account's delete left it (UI note 7).
    photo = _personal_photo(space)
    if photo is not None:
        try:
            photo.unlink()
        except OSError as exc:
            logger.warning("[spaces] the photo of space %s could not be removed", space, exc_info=True)
            raise SpaceDataRefused("files_remain", 503, _FILES_REMAIN) from exc
        erased["files"] += 1
    # The invitation the deleted person joined by, if that delete left it.
    from kazma_core.spaces import chat_apps, invitations

    invitations.forget_person(str(found_space.get("personal_of") or ""))

    chats_gone()
    chat_apps.forget_bindings(space)
    from kazma_core.config_store import get_config_store

    _refresh_copy(get_config_store())
    people.forget_space(space, by=by)
    logger.warning("[spaces] space erased space=%s by=%s rows=%d files=%d", space, by,
                   erased["rows"], erased["files"])
    return erased
