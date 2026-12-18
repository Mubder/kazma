"""SQLite-backed persistence for swarm tasks and worker metrics.

Provides the TaskStore class for persisting terminal tasks, querying
task history with pagination and filtering, and aggregating per-worker
daily metrics.  Also supports HITL checkpoint state persistence so that
paused pipelines survive server restarts.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kazma_core.swarm.task import (
    TERMINAL_STATUSES,
    SwarmTask,
    TaskResult,
    TaskStatus,
    TaskType,
)

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.db.sqlite_columns import add_missing_columns
from kazma_core.spaces.row_work import install_statements, statements_of
from kazma_core.swarm.single_operator import space_of_task

__all__ = [
    "DEFAULT_TASK_RETENTION_DAYS",
    "MAX_TASK_RETENTION_DAYS",
    "TASK_RETENTION_KEY",
    "TaskStore",
    "parse_task_retention_days",
    "prune_finished_tasks",
    "task_retention_days",
]

#: Settings key: days finished swarm tasks are kept; ``0`` keeps every task.
TASK_RETENTION_KEY = "swarm.task_retention_days"
DEFAULT_TASK_RETENTION_DAYS = 30
MAX_TASK_RETENTION_DAYS = 3650

#: Statuses a task never leaves, and so the only ones retention deletes.
_FINISHED_STATUSES = tuple(sorted(s.value for s in TERMINAL_STATUSES))

from kazma_core.db.pg_helpers import json_dumps as _pg_json

logger = logging.getLogger(__name__)

from kazma_core.paths import swarm_tasks_db as _swarm_tasks_db

#: Resolved via paths so KAZMA_DATA_DIR is honoured.
_DEFAULT_DB = str(_swarm_tasks_db())

_SCHEMA = """
CREATE TABLE IF NOT EXISTS swarm_tasks (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL,
    workers TEXT NOT NULL DEFAULT '[]',
    result TEXT,
    context TEXT DEFAULT '',
    dependencies TEXT DEFAULT '[]',
    fallback_chain TEXT DEFAULT '[]',
    validation_schema TEXT DEFAULT '',
    aggregation TEXT DEFAULT '',
    timeout REAL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    sort_at TEXT,
    cost REAL DEFAULT 0.0,
    tokens INTEGER DEFAULT 0,
    metadata TEXT DEFAULT '{}',
    generation INTEGER DEFAULT 0,
    run_id TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_swarm_tasks_status ON swarm_tasks(status);
CREATE INDEX IF NOT EXISTS idx_swarm_tasks_type ON swarm_tasks(type);
CREATE INDEX IF NOT EXISTS idx_swarm_tasks_completed_at ON swarm_tasks(completed_at);
CREATE INDEX IF NOT EXISTS idx_swarm_tasks_created_at ON swarm_tasks(created_at);
-- NOTE: idx_swarm_tasks_sort_at is created AFTER the migration block below,
-- not here — on a DB created before the sort_at column existed, this script
-- runs against the OLD table (CREATE TABLE IF NOT EXISTS is a no-op) and an
-- index on a missing column aborts the whole _init_db ("no such column:
-- sort_at"), taking the SwarmManager down at boot.

CREATE TABLE IF NOT EXISTS swarm_worker_metrics (
    worker TEXT NOT NULL,
    date TEXT NOT NULL,
    tasks_completed INTEGER DEFAULT 0,
    tasks_failed INTEGER DEFAULT 0,
    avg_latency REAL DEFAULT 0.0,
    total_tokens INTEGER DEFAULT 0,
    total_cost REAL DEFAULT 0.0,
    PRIMARY KEY (worker, date)
);
"""


def _utc_now_iso() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def _utc_today() -> str:
    """Return the current UTC date as YYYY-MM-DD."""
    return datetime.now(UTC).strftime("%Y-%m-%d")


_TERMINAL_SQL = ", ".join(f"'{v}'" for v in _FINISHED_STATUSES)

#: The transition table as a write guard ({row}: the stored row, {new}: the
#: write). A finished row is left as it is, unless the write is the row's own
#: status at its own generation; nothing goes back to pending; an older
#: generation never overwrites a newer one.
_PERSIST_GUARD = (
    "({row}.status = {new}.status AND {row}.generation = {new}.generation) OR ("
    "{row}.status NOT IN (" + _TERMINAL_SQL + ") "
    "AND NOT ({new}.status = 'pending' AND {row}.status <> 'pending') "
    "AND {new}.generation >= {row}.generation)"
)
#: Admission to RUNNING: from pending or paused, at the next generation only.
_ADMIT_GUARD = (
    "{row}.status IN ('pending', 'paused') AND {row}.generation = {new}.generation - 1"
)


def _pg_execute(sql: str, params: Any = None) -> Any:
    """Every Postgres statement of this store, with no NUL in any parameter
    (Swarm audit SW-E16): a worker's text can carry U+0000, which Postgres
    TEXT refuses -- the result JSON was cleaned, the prompt and context were
    not, so one such task never reached the table. SQLite keeps NUL; the two
    backends store the same text now (U+FFFD for NUL, as
    ``pg_helpers.json_dumps`` does)."""
    from kazma_core.db.pg_helpers import get_pool, strip_nul

    if params is not None:
        params = strip_nul(params)
    return get_pool().execute(sql, params)


def _pg_execute_one(sql: str, params: Any = None) -> Any:
    """:func:`_pg_execute` for a statement that returns one row."""
    from kazma_core.db.pg_helpers import get_pool, strip_nul

    if params is not None:
        params = strip_nul(params)
    return get_pool().execute_one(sql, params)


def _like_escape(text: str) -> str:
    """*text* as a literal inside a LIKE pattern (escape: backslash)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


#: A worker output this long or longer is stored once (SW-E15).
_REF_MIN_CHARS = 512
_REF_KEY = "$swarm_output_ref"


def _compact_outputs(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """Replace each other copy of a large worker output in *result* (the
    aggregate, the opinions, the blackboard snapshots in its metadata) with
    a reference to the worker result that holds it. A stored row held each
    output about four times (Swarm audit SW-E15: 4.51 bytes per byte)."""
    if not isinstance(result, dict):
        return result
    index: dict[str, int] = {}
    for i, wr in enumerate(result.get("worker_results") or []):
        out = wr.get("output") if isinstance(wr, dict) else None
        if isinstance(out, str) and len(out) >= _REF_MIN_CHARS:
            index.setdefault(out, i)
    if not index:
        return result

    def walk(value: Any) -> Any:
        if isinstance(value, str) and len(value) >= _REF_MIN_CHARS and value in index:
            return {_REF_KEY: index[value]}
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    compact = dict(result)
    for key in ("aggregated_output", "synthesized_output", "individual_opinions", "metadata"):
        if key in compact:
            compact[key] = walk(compact[key])
    return compact


def _expand_outputs(result: Any) -> Any:
    """The inverse of :func:`_compact_outputs`."""
    if not isinstance(result, dict):
        return result
    outputs = [wr.get("output") if isinstance(wr, dict) else None
               for wr in (result.get("worker_results") or [])]

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            if set(value) == {_REF_KEY} and isinstance(value[_REF_KEY], int) \
                    and 0 <= value[_REF_KEY] < len(outputs):
                return outputs[value[_REF_KEY]]
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    expanded = dict(result)
    for key in ("aggregated_output", "synthesized_output", "individual_opinions", "metadata"):
        if key in expanded:
            expanded[key] = walk(expanded[key])
    return expanded


#: The swarm's own Postgres schema beside the core one (postgres_pool):
#: task columns and its worker metrics. A module constant, so the second
#: lock's reference schema (``db.reference_schema``) runs the same
#: statements the store does.
PG_SCHEMA = """
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS dependencies JSONB DEFAULT '[]'::jsonb;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS fallback_chain JSONB DEFAULT '[]'::jsonb;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS validation_schema TEXT DEFAULT '';
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS aggregation TEXT DEFAULT '';
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS timeout DOUBLE PRECISION;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS workspace_id TEXT;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS sort_at TEXT;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS generation INTEGER DEFAULT 0;
            ALTER TABLE kazma_swarm_tasks ADD COLUMN IF NOT EXISTS run_id TEXT DEFAULT '';
            CREATE INDEX IF NOT EXISTS idx_kazma_swarm_tasks_sort_at ON kazma_swarm_tasks(sort_at DESC);
            CREATE TABLE IF NOT EXISTS kazma_swarm_worker_metrics (
                worker TEXT NOT NULL,
                date TEXT NOT NULL,
                tasks_completed INTEGER DEFAULT 0,
                tasks_failed INTEGER DEFAULT 0,
                avg_latency DOUBLE PRECISION DEFAULT 0.0,
                total_tokens INTEGER DEFAULT 0,
                total_cost DOUBLE PRECISION DEFAULT 0.0,
                PRIMARY KEY (worker, date)
            );
            """


class TaskStore:
    """Persistence for swarm tasks and worker metrics.

    Uses SQLite by default, or Postgres (``kazma_swarm_tasks``) when
    ``KAZMA_DATABASE_URL`` is configured.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = str(db_path or _DEFAULT_DB)
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._pg = False
        try:
            from kazma_core.db.pg_helpers import use_postgres

            self._pg = use_postgres()
        except Exception:
            # Tasks would land in a local file the other replicas never read.
            logger.warning("[TaskStore] could not tell whether Postgres is configured; "
                           "using the local SQLite store", exc_info=True)
            self._pg = False
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Return (or create) the SQLite connection."""
        if self._pg:
            raise RuntimeError("SQLite connection requested while Postgres backend active")
        if self._conn is None:
            # Autocommit: every write here is one statement, and one that
            # raises cannot leave the write lock held
            # (tests/test_sqlite_kept_connections.py).
            self._conn = sqlite3.connect(self._db_path, check_same_thread=False, isolation_level=None)
            self._conn.row_factory = sqlite3.Row
            apply_sqlite_pragmas(self._conn)
            # The RUNNING row is crash evidence: it must survive a power cut,
            # not only a process crash (Swarm audit SW-E16; WAL's NORMAL can
            # lose the last commits to an OS crash).
            self._conn.execute("PRAGMA synchronous=FULL")
        return self._conn

    def _init_db(self) -> None:
        """Create tables if they do not exist."""
        if self._pg:
            from kazma_core.db.pg_helpers import get_pool

            get_pool()
            # Extra columns for full task fidelity on Postgres
            pool = get_pool()
            ddl_extra = PG_SCHEMA
            try:
                from kazma_core.db.pg_schema import ensure_schema

                # The first swarm tool of a turn makes a store too.
                with install_statements("the swarm's tables, made for every space"), pool.connection() as conn:
                    with conn.cursor() as cur:
                        ensure_schema(cur, ddl_extra)
                    conn.commit()
            except Exception as exc:
                from kazma_core.db.pg_helpers import no_other_store_on_refusal

                # A refusal is no outage the next start mends (S4-01, H2).
                no_other_store_on_refusal(exc, "[TaskStore]")
                # A column missing here fails every task write that names it.
                logger.warning(
                    "[TaskStore] Postgres schema update failed; swarm task writes "
                    "may fail until it succeeds (retried on the next start)",
                    exc_info=True,
                )
            logger.info("[TaskStore] using Postgres backend")
            return
        with self._lock:
            conn = self._get_conn()
            conn.executescript(_SCHEMA)
            added = add_missing_columns(
                conn,
                "swarm_tasks",
                (
                    ("context", "TEXT DEFAULT ''"),
                    ("dependencies", "TEXT DEFAULT '[]'"),
                    ("fallback_chain", "TEXT DEFAULT '[]'"),
                    ("validation_schema", "TEXT DEFAULT ''"),
                    ("aggregation", "TEXT DEFAULT ''"),
                    ("timeout", "REAL"),
                    ("workspace_id", "TEXT"),
                    ("sort_at", "TEXT"),
                    ("generation", "INTEGER DEFAULT 0"),
                    ("run_id", "TEXT DEFAULT ''"),
                ),
            )
            if "sort_at" in added:
                # Rows from before the column sort by when they finished (or began).
                conn.execute(
                    "UPDATE swarm_tasks SET sort_at = COALESCE(completed_at, created_at) WHERE sort_at IS NULL"
                )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_swarm_tasks_sort_at ON swarm_tasks(sort_at DESC)")

    def close(self) -> None:
        """Close the database connection. Holds the lock: the engine writes
        from threads (SW-E07), and freeing the handle under a statement is a
        crash on Windows (AGENTS §8's ConfigStore lesson)."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def clear(self) -> None:
        """Delete all rows from both tables. Useful for test isolation."""
        with self._lock:
            if self._pg:
                _pg_execute("DELETE FROM kazma_swarm_tasks")
                _pg_execute("DELETE FROM kazma_swarm_worker_metrics")
                return
            conn = self._get_conn()
            conn.execute("DELETE FROM swarm_tasks")
            conn.execute("DELETE FROM swarm_worker_metrics")

    # ------------------------------------------------------------------
    # Task CRUD
    # ------------------------------------------------------------------

    def persist_task(self, task: SwarmTask) -> bool:
        """Write *task*'s row, if the transition table allows it.

        One table for every backend (Swarm audit SW-E03): a finished status
        is never left; a row is never sent back to ``pending``; a write from
        an older generation than the row's is refused (a superseded run's
        late result); writing a row's own status and generation again (its
        metadata, a repeated save) is allowed. Returns whether the row was
        written. A refused write changes nothing -- the caller keeps it as
        orphan evidence (:meth:`record_orphan`) if it carries a result.
        """
        return self._upsert(task, guard=_PERSIST_GUARD)

    def admit(self, task: SwarmTask) -> bool:
        """Record *task* RUNNING under its new generation, once.

        The admission compare-and-set: the row must be absent, or ``pending``
        or ``paused`` at the generation just before *task*'s. A second
        admission of the same id -- another dispatch of it, another process,
        a second approval of one checkpoint -- finds the row already at this
        generation and is refused (False)."""
        return self._upsert(task, guard=_ADMIT_GUARD)

    def _upsert(self, task: SwarmTask, *, guard: str) -> bool:
        result_json: str | None = None
        if task.result is not None:
            # Re-encoded NUL-free: worker output can carry tool text with
            # U+0000, which Postgres jsonb rejects (pg_helpers.strip_nul).
            # Each large worker output once (SW-E15): its other copies are
            # references, expanded when the row is read.
            result_json = _pg_json(_compact_outputs(json.loads(task.result.to_json())))

        cost = 0.0
        tokens = 0
        if task.result is not None:
            cost = task.result.total_cost
            tokens = task.result.total_tokens

        type_s = task.type.value if isinstance(task.type, TaskType) else str(task.type)
        status_s = task.status.value if isinstance(task.status, TaskStatus) else str(task.status)
        workers_j = _pg_json(task.workers)
        deps_j = _pg_json(getattr(task, "dependencies", []))
        fb_j = _pg_json(getattr(task, "fallback_chain", []))
        vs = (
            _pg_json(getattr(task, "validation_schema", None))
            if getattr(task, "validation_schema", None)
            else ""
        )
        meta_j = _pg_json(task.metadata)
        sort_at = task.completed_at or task.created_at or _utc_now_iso()
        generation = int(getattr(task, "generation", 0) or 0)
        run_id = str(getattr(task, "run_id", "") or "")

        with self._lock:
            if self._pg:
                rows = _pg_execute(
                    f"""
                    INSERT INTO kazma_swarm_tasks (
                        id, type, prompt, status, workers, result, context,
                        dependencies, fallback_chain, validation_schema, aggregation,
                        timeout, created_at, started_at, completed_at, sort_at, cost, tokens,
                        metadata, workspace_id, generation, run_id
                    ) VALUES (
                        %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s,
                        %s::jsonb, %s::jsonb, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        type = EXCLUDED.type,
                        prompt = EXCLUDED.prompt,
                        status = EXCLUDED.status,
                        workers = EXCLUDED.workers,
                        result = EXCLUDED.result,
                        context = EXCLUDED.context,
                        dependencies = EXCLUDED.dependencies,
                        fallback_chain = EXCLUDED.fallback_chain,
                        validation_schema = EXCLUDED.validation_schema,
                        aggregation = EXCLUDED.aggregation,
                        timeout = EXCLUDED.timeout,
                        created_at = EXCLUDED.created_at,
                        started_at = EXCLUDED.started_at,
                        completed_at = EXCLUDED.completed_at,
                        sort_at = EXCLUDED.sort_at,
                        cost = EXCLUDED.cost,
                        tokens = EXCLUDED.tokens,
                        metadata = EXCLUDED.metadata,
                        workspace_id = EXCLUDED.workspace_id,
                        generation = EXCLUDED.generation,
                        run_id = EXCLUDED.run_id
                    WHERE {guard.format(row="kazma_swarm_tasks", new="EXCLUDED")}
                    RETURNING id
                    """,
                    (
                        task.id, type_s, task.prompt, status_s, workers_j,
                        result_json or "null",
                        task.context or "",
                        deps_j, fb_j, vs,
                        getattr(task, "aggregation", "") or "",
                        getattr(task, "timeout", None),
                        task.created_at, task.started_at, task.completed_at, sort_at,
                        cost, tokens, meta_j,
                        getattr(task, "workspace_id", None),
                        generation, run_id,
                    ),
                )
                return bool(rows)
            conn = self._get_conn()
            cur = conn.execute(
                f"""INSERT INTO swarm_tasks
                   (id, type, prompt, status, workers, result,
                    context, dependencies, fallback_chain,
                    validation_schema, aggregation, timeout,
                    created_at, started_at, completed_at, sort_at, cost, tokens,
                    metadata, workspace_id, generation, run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                    type = excluded.type, prompt = excluded.prompt,
                    status = excluded.status, workers = excluded.workers,
                    result = excluded.result, context = excluded.context,
                    dependencies = excluded.dependencies,
                    fallback_chain = excluded.fallback_chain,
                    validation_schema = excluded.validation_schema,
                    aggregation = excluded.aggregation, timeout = excluded.timeout,
                    created_at = excluded.created_at, started_at = excluded.started_at,
                    completed_at = excluded.completed_at, sort_at = excluded.sort_at,
                    cost = excluded.cost, tokens = excluded.tokens,
                    metadata = excluded.metadata, workspace_id = excluded.workspace_id,
                    generation = excluded.generation, run_id = excluded.run_id
                   WHERE {guard.format(row="swarm_tasks", new="excluded")}""",
                (
                    task.id, type_s, task.prompt, status_s, workers_j, result_json,
                    task.context or "", deps_j, fb_j, vs,
                    getattr(task, "aggregation", "") or "",
                    getattr(task, "timeout", None),
                    task.created_at, task.started_at, task.completed_at, sort_at,
                    cost, tokens, meta_j,
                    getattr(task, "workspace_id", None),
                    generation, run_id,
                ),
            )
            return cur.rowcount > 0

    def record_orphan(self, task_id: str, evidence: dict[str, Any]) -> None:
        """Keep a refused late result as evidence on the task's row
        (``metadata.orphan_results``, the newest five), never as its result.
        A superseded run's outcome is what happened to that run; the row's
        own outcome stands (Swarm audit SW-E03)."""
        current = self.get_task(task_id)
        if current is None:
            return
        meta = dict(current.metadata or {})
        orphans = list(meta.get("orphan_results") or [])
        orphans.append(evidence)
        meta["orphan_results"] = orphans[-5:]
        meta_j = _pg_json(meta)
        with self._lock:
            if self._pg:
                _pg_execute(
                    "UPDATE kazma_swarm_tasks SET metadata = %s::jsonb WHERE id = %s", (meta_j, task_id),
                )
                return
            self._get_conn().execute("UPDATE swarm_tasks SET metadata = ? WHERE id = ?", (meta_j, task_id))

    def get_task(self, task_id: str) -> SwarmTask | None:
        """Retrieve a persisted task by its id, or ``None``."""
        with self._lock:
            if self._pg:
                row = _pg_execute_one(
                    "SELECT * FROM kazma_swarm_tasks WHERE id = %s", (task_id,)
                )
                if row is None:
                    return None
                return self._dict_to_task(row)
            conn = self._get_conn()
            row = conn.execute(
                "SELECT * FROM swarm_tasks WHERE id = ?", (task_id,)
            ).fetchone()

        if row is None:
            return None
        return self._row_to_task(row)

    def list_tasks(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        status: str | None = None,
        task_type: str | None = None,
        worker: str | None = None,
        include_count: bool = False,
        metadata_filter: dict[str, str] | None = None,
        query: str | None = None,
    ) -> list[SwarmTask] | tuple[list[SwarmTask], int]:
        """Return persisted tasks with optional filtering and pagination.

        Results are sorted by ``completed_at`` descending (most recent first).

        Args:
            page: 1-based page number.
            page_size: Number of items per page.
            status: Filter by task status (e.g. ``"completed"``).
            task_type: Filter by task type (e.g. ``"consult"``).
            worker: Filter to tasks involving this worker name.
            include_count: If ``True``, return ``(tasks, total_count)``.
            metadata_filter: Filter by metadata key-value pairs (e.g.
                ``{"kind": "research"}``). Uses ``json_extract`` on SQLite
                and ``@>`` JSONB containment on Postgres.

        Returns:
            A list of :class:`SwarmTask` objects, or a tuple of
            ``(tasks, total_count)`` when *include_count* is ``True``.
        """
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        offset = (page - 1) * page_size

        # Multi-tenant hard filter: inject tenant_id unless caller opts out
        # via metadata_filter={"tenant_id": "*"} or KAZMA_TENANT_FILTER=0.
        metadata_filter = dict(metadata_filter or {})
        # Kazma's own work asks for every space's with "*": the word, never a
        # value to look for (with KAZMA_TENANT_FILTER=0 it matched nothing).
        every = metadata_filter.get("tenant_id") == "*"
        if every:
            metadata_filter.pop("tenant_id")
        from kazma_core.spaces.scope import OWNER_SPACE_ID, require_space_id, spaces_enforced

        # The owner's list, as ``scope.space_of_record`` reads a task's space:
        # a task of before Spaces names none, or an empty one.
        owners = False
        if spaces_enforced() and not every:
            # Spaces S1-15: a space's list is its own, whatever the older
            # switches say; with no space bound it is refused (NoSpaceBound),
            # never every space's.
            metadata_filter["tenant_id"] = require_space_id()
            owners = metadata_filter["tenant_id"] == OWNER_SPACE_ID
        try:
            import os as _os_tf

            filter_on = (_os_tf.environ.get("KAZMA_TENANT_FILTER") or "1").strip().lower() not in (
                "0", "false", "off", "no",
            )
            if filter_on:
                from kazma_core.tenant_isolation import multi_user_or_production, require_tenant_id

                if not every and multi_user_or_production():
                    metadata_filter.setdefault("tenant_id", require_tenant_id())
        except Exception:
            # Without the tenant filter the list is every tenant's (SW-E14).
            logger.warning("[TaskStore] could not apply the tenant filter to the task list", exc_info=True)
        if owners:
            metadata_filter.pop("tenant_id", None)
        if not metadata_filter:
            metadata_filter = None

        with self._lock:
            if self._pg:
                conditions: list[str] = []
                params: list[Any] = []
                if status:
                    conditions.append("status = %s")
                    params.append(status)
                if task_type:
                    conditions.append("type = %s")
                    params.append(task_type)
                if worker:
                    conditions.append("workers @> %s::jsonb")
                    params.append(_pg_json([worker]))
                if metadata_filter:
                    conditions.append("metadata @> %s::jsonb")
                    params.append(_pg_json(metadata_filter))
                if owners:
                    conditions.append("COALESCE(NULLIF(metadata->>'tenant_id', ''), %s) = %s")
                    params += [OWNER_SPACE_ID, OWNER_SPACE_ID]
                if query:
                    conditions.append("prompt ILIKE %s ESCAPE '\\'")
                    params.append(f"%{_like_escape(query)}%")
                where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""
                total = 0
                if include_count:
                    count_row = _pg_execute_one(
                        f"SELECT COUNT(*) AS cnt FROM kazma_swarm_tasks {where_clause}",
                        params,
                    )
                    total = int(count_row["cnt"]) if count_row else 0
                rows = _pg_execute(
                    f"""SELECT * FROM kazma_swarm_tasks {where_clause}
                        ORDER BY COALESCE(sort_at, completed_at, created_at) DESC
                        LIMIT %s OFFSET %s""",
                    params + [page_size, offset],
                )
                tasks = [self._dict_to_task(r) for r in rows]
                if include_count:
                    return tasks, total
                return tasks

            conditions = []
            params = []
            if status:
                conditions.append("status = ?")
                params.append(status)
            if task_type:
                conditions.append("type = ?")
                params.append(task_type)
            if worker:
                conditions.append(
                    "EXISTS (SELECT 1 FROM json_each(workers) WHERE value = ?)"
                )
                params.append(worker)
            if metadata_filter:
                for mkey, mval in metadata_filter.items():
                    conditions.append("json_extract(metadata, ?) = ?")
                    params.append(f"$.{mkey}")
                    params.append(mval)
            if owners:
                conditions.append("COALESCE(NULLIF(json_extract(metadata, '$.tenant_id'), ''), ?) = ?")
                params += [OWNER_SPACE_ID, OWNER_SPACE_ID]
            if query:
                conditions.append("prompt LIKE ? ESCAPE '\\'")
                params.append(f"%{_like_escape(query)}%")

            where_clause = ""
            if conditions:
                where_clause = "WHERE " + " AND ".join(conditions)

            conn = self._get_conn()
            total = 0
            if include_count:
                count_row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM swarm_tasks {where_clause}",
                    params,
                ).fetchone()
                total = count_row["cnt"] if count_row else 0
            rows = conn.execute(
                f"""SELECT * FROM swarm_tasks {where_clause}
                    ORDER BY COALESCE(sort_at, completed_at, created_at) DESC
                    LIMIT ? OFFSET ?""",
                params + [page_size, offset],
            ).fetchall()

        tasks = [self._row_to_task(row) for row in rows]
        if include_count:
            return tasks, total
        return tasks

    @install_statements("finished tasks past their keep, of every space")
    def prune_tasks(self, retention_days: int = 30) -> int:
        """Prune finished swarm tasks older than retention_days (audit M3).

        Deletes completed, failed, cancelled and timed-out tasks whose
        sort_at is older than the cutoff; paused, pending and running tasks
        are never touched. ``retention_days`` is at least 1 here — "keep
        everything" is :func:`prune_finished_tasks` not calling this.
        """
        from datetime import timedelta
        cutoff = (datetime.now(UTC) - timedelta(days=max(1, int(retention_days)))).isoformat()
        with self._lock:
            if self._pg:
                # RETURNING is what makes the count: the pool hands back rows
                # only for a statement that produces them, so without it a
                # delete of any size came back as [] and this reported 0.
                res = _pg_execute(
                    """DELETE FROM kazma_swarm_tasks
                       WHERE status = ANY(%s)
                         AND COALESCE(sort_at, completed_at, created_at) < %s
                       RETURNING id""",
                    (list(_FINISHED_STATUSES), cutoff),
                )
                deleted = len(res)
                if deleted:
                    logger.info("[TaskStore] pruned %d terminal tasks older than %d days", deleted, retention_days)
                gone = _pg_execute(
                    "DELETE FROM kazma_swarm_worker_metrics WHERE date < %s RETURNING worker",
                    (cutoff[:10],),
                )
                if gone:
                    logger.info("[TaskStore] pruned %d worker-metric days older than %d days", len(gone), retention_days)
                return deleted

            conn = self._get_conn()
            marks = ", ".join("?" for _ in _FINISHED_STATUSES)
            cur = conn.execute(
                f"""DELETE FROM swarm_tasks
                   WHERE status IN ({marks})
                     AND COALESCE(sort_at, completed_at, created_at) < ?""",
                (*_FINISHED_STATUSES, cutoff),
            )
            deleted = cur.rowcount
            if deleted:
                logger.info("[TaskStore] pruned %d terminal tasks older than %d days", deleted, retention_days)
            gone = conn.execute("DELETE FROM swarm_worker_metrics WHERE date < ?", (cutoff[:10],)).rowcount
            if gone:
                logger.info("[TaskStore] pruned %d worker-metric days older than %d days", gone, retention_days)
            return deleted

    def delete_task(self, task_id: str) -> bool:
        """Delete one task by id, on either backend. True when a row went.

        The research panel's Delete ran its own SQL against both tables
        (Postgres by the pool, SQLite through ``_get_conn``); the store is the
        one place that knows its tables.

        What the pipeline log keeps of it goes first (25 Nov 2026): the log
        names a task by its id alone, so once the row was gone no later erase
        found its workers' output. A log that cannot be written fails the
        delete, and the row is there to try again by.
        """
        from kazma_core.swarm.memory.pipeline_logger import forget_pipeline_logs

        forget_pipeline_logs(task_id)
        with self._lock:
            if self._pg:
                return bool(_pg_execute(
                    "DELETE FROM kazma_swarm_tasks WHERE id = %s RETURNING id", (task_id,)
                ))
            conn = self._get_conn()
            cur = conn.execute("DELETE FROM swarm_tasks WHERE id = ?", (task_id,))
            return (cur.rowcount or 0) > 0

    @install_statements("every space's paused tasks, put back at a start")
    def get_paused_tasks(self) -> list[SwarmTask]:
        """Return all tasks with status='paused' (for HITL restore on restart)."""
        with self._lock:
            if self._pg:
                rows = _pg_execute(
                    "SELECT * FROM kazma_swarm_tasks WHERE status = %s ORDER BY created_at DESC",
                    ("paused",),
                )
                return [self._dict_to_task(r) for r in rows]
            conn = self._get_conn()
            rows = conn.execute(
                "SELECT * FROM swarm_tasks WHERE status = ? ORDER BY created_at DESC",
                ("paused",),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def requeue_orphaned_running(self, max_recovery: int = 3) -> dict[str, list[str]]:
        """Recover tasks orphaned in 'running' state by a process crash.

        A crash cannot prove whether a running task's external effects finished.
        Record a failed result with ``execution_outcome=unknown`` for inspection;
        never requeue whole-agent work. ``max_recovery`` is retained for caller
        compatibility, but cannot authorize unsafe effect replay.

        Returns:
            ``{"requeued": [...ids], "failed": [...ids]}``.
        """
        requeued: list[str] = []
        failed: list[str] = []
        with install_statements("every space's running tasks, listed at a start"), self._lock:
            if self._pg:
                rows = _pg_execute(
                    "SELECT * FROM kazma_swarm_tasks WHERE status = %s",
                    ("running",),
                )
                orphans = [self._dict_to_task(r) for r in rows]
            else:
                conn = self._get_conn()
                orphans = [
                    self._row_to_task(row)
                    for row in conn.execute(
                        "SELECT * FROM swarm_tasks WHERE status = ?", ("running",)
                    ).fetchall()
                ]
        for task in orphans:
            metadata = dict(task.metadata or {})
            count = int(metadata.get("recovery_count", 0) or 0) + 1
            metadata["recovery_count"] = count
            task.metadata = metadata
            task.status = TaskStatus.FAILED
            task.completed_at = datetime.now(UTC).isoformat()
            metadata["execution_outcome"] = "unknown"
            journal = metadata.get("step_journal") or {}
            where = (
                f" It stopped in step {journal.get('step')} ({journal.get('state')})."
                if journal else ""
            )
            metadata["recovery_error"] = (
                "Interrupted by process exit; external effects may already have completed."
                + where
                + " Inspect checkpoints, Temporal history and actual effects before resubmitting. "
                "Automatic replay was refused."
            )
            task.result = TaskResult(
                task_id=task.id, status="failed", error=metadata["recovery_error"],
                metadata=dict(metadata),
            )
            try:
                with statements_of(space_of_task(task)):
                    written = self.persist_task(task)
            except Exception as exc:  # noqa: BLE001 — recovery must not abort boot
                logger.warning(
                    "[TaskStore] Failed to requeue orphaned task %s: %s", task.id, exc
                )
                written = False
            if written:
                failed.append(task.id)
            else:
                # The store refused (or could not take) the failed row: the
                # task is NOT recovered, and counting it would say it was
                # (FA-109). It stays RUNNING for the next start to decide.
                from kazma_core.metrics import record_swarm_failure

                logger.warning(
                    "[TaskStore] Orphaned task %s was not recorded failed; it stays "
                    "running for the next start", task.id,
                )
                record_swarm_failure("task_write")
        if requeued or failed:
            logger.info(
                "[TaskStore] Orphan recovery: %d requeued, %d terminally failed",
                len(requeued),
                len(failed),
            )
        return {"requeued": requeued, "failed": failed}

    # ------------------------------------------------------------------
    # Worker metrics
    # ------------------------------------------------------------------

    @install_statements("the workers' metrics: one table of the install's, no space's (S4-01)")
    def record_worker_metric(
        self,
        *,
        worker: str,
        tasks_completed: int = 0,
        tasks_failed: int = 0,
        latency: float = 0.0,
        tokens: int = 0,
        cost: float = 0.0,
        date: str | None = None,
    ) -> None:
        """Record (or accumulate) worker metrics for a given day.

        The average latency is computed as a weighted running average
        across all tasks recorded for the same ``(worker, date)`` pair.
        """
        metric_date = date or _utc_today()
        total_tasks = tasks_completed + tasks_failed
        avg = latency if total_tasks > 0 else 0.0
        params = (
            worker, metric_date, tasks_completed, tasks_failed, avg, tokens, cost,
        )

        with self._lock:
            if self._pg:
                # M-14: SQL-side increments so two replicas cannot lose a
                # SELECT-then-UPDATE race. PRIMARY KEY (worker, date).
                _pg_execute(
                    """INSERT INTO kazma_swarm_worker_metrics
                           (worker, date, tasks_completed, tasks_failed,
                            avg_latency, total_tokens, total_cost)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (worker, date) DO UPDATE SET
                         tasks_completed = kazma_swarm_worker_metrics.tasks_completed
                             + EXCLUDED.tasks_completed,
                         tasks_failed = kazma_swarm_worker_metrics.tasks_failed
                             + EXCLUDED.tasks_failed,
                         total_tokens = kazma_swarm_worker_metrics.total_tokens
                             + EXCLUDED.total_tokens,
                         total_cost = kazma_swarm_worker_metrics.total_cost
                             + EXCLUDED.total_cost,
                         avg_latency = CASE
                           WHEN (kazma_swarm_worker_metrics.tasks_completed
                                 + kazma_swarm_worker_metrics.tasks_failed
                                 + EXCLUDED.tasks_completed
                                 + EXCLUDED.tasks_failed) > 0
                           THEN (
                             kazma_swarm_worker_metrics.avg_latency
                               * (kazma_swarm_worker_metrics.tasks_completed
                                  + kazma_swarm_worker_metrics.tasks_failed)
                             + EXCLUDED.avg_latency
                               * (EXCLUDED.tasks_completed + EXCLUDED.tasks_failed)
                           ) / (kazma_swarm_worker_metrics.tasks_completed
                                + kazma_swarm_worker_metrics.tasks_failed
                                + EXCLUDED.tasks_completed
                                + EXCLUDED.tasks_failed)
                           ELSE 0
                         END""",
                    params,
                )
                return

            conn = self._get_conn()
            conn.execute(
                """INSERT INTO swarm_worker_metrics
                       (worker, date, tasks_completed, tasks_failed,
                        avg_latency, total_tokens, total_cost)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(worker, date) DO UPDATE SET
                     tasks_completed = swarm_worker_metrics.tasks_completed
                         + excluded.tasks_completed,
                     tasks_failed = swarm_worker_metrics.tasks_failed
                         + excluded.tasks_failed,
                     total_tokens = swarm_worker_metrics.total_tokens
                         + excluded.total_tokens,
                     total_cost = swarm_worker_metrics.total_cost
                         + excluded.total_cost,
                     avg_latency = CASE
                       WHEN (swarm_worker_metrics.tasks_completed
                             + swarm_worker_metrics.tasks_failed
                             + excluded.tasks_completed
                             + excluded.tasks_failed) > 0
                       THEN (
                         swarm_worker_metrics.avg_latency
                           * (swarm_worker_metrics.tasks_completed
                              + swarm_worker_metrics.tasks_failed)
                         + excluded.avg_latency
                           * (excluded.tasks_completed + excluded.tasks_failed)
                       ) / (swarm_worker_metrics.tasks_completed
                            + swarm_worker_metrics.tasks_failed
                            + excluded.tasks_completed
                            + excluded.tasks_failed)
                       ELSE 0
                     END""",
                params,
            )

    @install_statements("the workers' metrics: one table of the install's, no space's (S4-01)")
    def get_worker_metrics(self, worker: str) -> list[dict[str, Any]]:
        """Return daily metrics for a given worker, newest first."""
        with self._lock:
            if self._pg:
                rows = _pg_execute(
                    """SELECT worker, date, tasks_completed, tasks_failed,
                              avg_latency, total_tokens, total_cost
                       FROM kazma_swarm_worker_metrics
                       WHERE worker = %s
                       ORDER BY date DESC""",
                    (worker,),
                )
                return [dict(r) for r in rows]
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT worker, date, tasks_completed, tasks_failed,
                          avg_latency, total_tokens, total_cost
                   FROM swarm_worker_metrics
                   WHERE worker = ?
                   ORDER BY date DESC""",
                (worker,),
            ).fetchall()
        return [dict(row) for row in rows]

    @install_statements("the workers' metrics: one table of the install's, no space's (S4-01)")
    def get_all_worker_metrics(self) -> list[dict[str, Any]]:
        """Return aggregated metrics for all workers."""
        with self._lock:
            if self._pg:
                rows = _pg_execute(
                    """SELECT worker, SUM(tasks_completed) AS tasks_completed,
                              SUM(tasks_failed) AS tasks_failed,
                              COALESCE(SUM(avg_latency * (tasks_completed + tasks_failed))
                                  / NULLIF(SUM(tasks_completed + tasks_failed), 0), 0.0) AS avg_latency,
                              SUM(total_tokens) AS total_tokens,
                              SUM(total_cost) AS total_cost
                       FROM kazma_swarm_worker_metrics
                       GROUP BY worker
                       ORDER BY worker""",
                )
                return [dict(r) for r in rows]
            conn = self._get_conn()
            rows = conn.execute(
                """SELECT worker, SUM(tasks_completed) AS tasks_completed,
                          SUM(tasks_failed) AS tasks_failed,
                              COALESCE(SUM(avg_latency * (tasks_completed + tasks_failed))
                              / NULLIF(SUM(tasks_completed + tasks_failed), 0), 0.0) AS avg_latency,
                          SUM(total_tokens) AS total_tokens,
                          SUM(total_cost) AS total_cost
                   FROM swarm_worker_metrics
                   GROUP BY worker
                   ORDER BY worker""",
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @classmethod
    def _dict_to_task(cls, row: dict[str, Any]) -> SwarmTask:
        """Convert a Postgres dict row into a SwarmTask."""
        def _j(key: str, default: Any = None) -> Any:
            val = row.get(key)
            if val is None:
                return default
            if isinstance(val, (dict, list)):
                return val
            if isinstance(val, str) and val:
                try:
                    return json.loads(val)
                except Exception:
                    return default
            return default

        result_data = _expand_outputs(_j("result"))
        metadata = _j("metadata") or {}
        workers = _j("workers") or []
        task = SwarmTask(
            id=row["id"],
            type=row["type"],
            prompt=row["prompt"],
            status=row["status"],
            workers=workers if isinstance(workers, list) else [],
            result=TaskResult.from_dict(result_data) if isinstance(result_data, dict) else None,
            created_at=row.get("created_at") or "",
            started_at=row.get("started_at"),
            completed_at=row.get("completed_at"),
            cost_estimate=float(row.get("cost") or 0),
            metadata=metadata if isinstance(metadata, dict) else {},
        )
        task.context = row.get("context") or ""
        task.dependencies = _j("dependencies", []) or []
        task.fallback_chain = _j("fallback_chain", []) or []
        task.validation_schema = _j("validation_schema", None)
        task.aggregation = row.get("aggregation") or ""
        if row.get("timeout") is not None:
            task.timeout = float(row["timeout"])
        if row.get("workspace_id"):
            task.workspace_id = row["workspace_id"]
        task.generation = int(row.get("generation") or 0)
        task.run_id = str(row.get("run_id") or "")
        return task

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> SwarmTask:
        """Convert a SQLite row into a :class:`SwarmTask`."""
        result_data = _expand_outputs(json.loads(row["result"]) if row["result"] else None)
        metadata = json.loads(row["metadata"]) if row["metadata"] else {}
        workers = json.loads(row["workers"]) if row["workers"] else []

        def _safe_json(key: str, default: Any) -> Any:
            try:
                val = row[key] if key in row.keys() else None
                return json.loads(val) if val else default
            except (json.JSONDecodeError, TypeError, KeyError, IndexError):
                return default

        task = SwarmTask(
            id=row["id"],
            type=row["type"],
            prompt=row["prompt"],
            status=row["status"],
            workers=workers,
            result=TaskResult.from_dict(result_data) if result_data else None,
            created_at=row["created_at"] or "",
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            cost_estimate=float(row["cost"] or 0),
            metadata=metadata,
        )
        task.context = row["context"] if "context" in row.keys() else ""
        if "dependencies" in row.keys():
            task.dependencies = _safe_json("dependencies", [])
        if "fallback_chain" in row.keys():
            task.fallback_chain = _safe_json("fallback_chain", [])
        if "validation_schema" in row.keys():
            task.validation_schema = _safe_json("validation_schema", None)
        if "aggregation" in row.keys():
            task.aggregation = row["aggregation"] or ""
        if "timeout" in row.keys() and row["timeout"] is not None:
            task.timeout = float(row["timeout"])
        if "workspace_id" in row.keys() and row["workspace_id"]:
            task.workspace_id = row["workspace_id"]
        if "generation" in row.keys():
            task.generation = int(row["generation"] or 0)
        if "run_id" in row.keys():
            task.run_id = str(row["run_id"] or "")
        return task


# ---------------------------------------------------------------------------
# Retention: how long finished tasks are kept
# ---------------------------------------------------------------------------

#: Bad values already warned about, so a misconfiguration is reported once
#: rather than on every 15-minute sweep.
_warned_retention_values: set[str] = set()


def parse_task_retention_days(value: Any) -> int | None:
    """*value* as whole days from 0 to 3650, or ``None`` when it is not one."""
    if isinstance(value, bool):
        return None
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return days if 0 <= days <= MAX_TASK_RETENTION_DAYS else None


def task_retention_days(config_store: Any = None) -> int:
    """Days finished swarm tasks are kept (Settings ``swarm.task_retention_days``).

    ``0`` keeps every task; unset gives the default of 30. Read live, so a
    change in Settings applies at the next sweep. A stored value that is not a
    whole number of days falls back to the default, with one warning.
    """
    if config_store is None:
        from kazma_core.config_store import get_config_store

        config_store = get_config_store()
    raw = config_store.get(TASK_RETENTION_KEY)
    if raw is None or str(raw).strip() == "":
        return DEFAULT_TASK_RETENTION_DAYS
    days = parse_task_retention_days(raw)
    if days is None:
        if str(raw) not in _warned_retention_values:
            _warned_retention_values.add(str(raw))
            logger.warning(
                "[TaskStore] %s=%r is not a whole number of days from 0 to %d; "
                "keeping finished swarm tasks for %d days",
                TASK_RETENTION_KEY, raw, MAX_TASK_RETENTION_DAYS, DEFAULT_TASK_RETENTION_DAYS,
            )
        return DEFAULT_TASK_RETENTION_DAYS
    return days


def prune_finished_tasks(store: TaskStore | None = None) -> int:
    """Apply the retention setting: delete finished tasks older than it.

    Runs on the 15-minute maintenance cadence (``memory.worker_bootstrap``),
    against the running swarm engine's store when there is one. Returns how
    many tasks were deleted — always 0 when the setting keeps every task.
    ``prune_tasks`` existed for months with no caller, so history was never
    pruned at all (2026-09-25).
    """
    days = task_retention_days()
    if days == 0:
        return 0
    if store is not None:
        return store.prune_tasks(retention_days=days)
    from kazma_core.swarm.engine import get_swarm_engine

    engine = get_swarm_engine()
    running = getattr(engine, "task_store", None) if engine is not None else None
    if running is not None:
        return running.prune_tasks(retention_days=days)
    own = TaskStore()
    try:
        return own.prune_tasks(retention_days=days)
    finally:
        own.close()
