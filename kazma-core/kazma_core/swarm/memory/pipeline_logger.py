"""Unified pipeline logger — SQLite-backed SwarmMessageBus listener.

Captures EVERY pipeline step, tool execution, raw worker output, and
intermediate state to a SQLite database.  The Web UI reads this for
dense diagnostic logs regardless of where the command originated.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

__all__ = ["PipelineLogger", "close_pipeline_logger", "get_pipeline_logger"]

logger = logging.getLogger(__name__)

from kazma_core.paths import data_dir as _data_dir

#: Resolved via paths so KAZMA_DATA_DIR is honoured.
_DEFAULT_DB = str(_data_dir() / "pipeline_logs.db")

# Singleton connection
_conn: sqlite3.Connection | None = None
# Guards singleton init (logging is invoked from multiple worker threads).
_conn_lock = threading.Lock()


def _get_conn(db_path: str | None = None) -> sqlite3.Connection:
    """The process's pipeline-log connection, opened on first use, in the
    data dir in force then (not at import; see ``close_pipeline_logger``)."""
    global _conn
    if _conn is not None:
        return _conn
    with _conn_lock:
        if _conn is not None:  # double-checked
            return _conn
        db_path = db_path or str(_data_dir() / "pipeline_logs.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: pipeline logging is invoked from worker
        # threads other than the connection's creator; the default would raise
        # sqlite3.ProgrammingError. Write safety is provided by WAL +
        # busy_timeout (apply_sqlite_pragmas) (audit finding). Autocommit:
        # every write is one INSERT, and one that raises cannot leave the
        # write lock held (tests/test_sqlite_kept_connections.py).
        _conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        from kazma_core.config_store import apply_sqlite_pragmas

        apply_sqlite_pragmas(_conn)
        # Schema DDL runs INSIDE the lock so a racing second thread can't
        # observe a non-None _conn before the table exists and INSERT into a
        # missing table (audit finding).
        _conn.execute("""
            CREATE TABLE IF NOT EXISTS pipeline_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                correlation_id TEXT NOT NULL,
                worker_name TEXT DEFAULT '',
                stage TEXT DEFAULT '',
                level TEXT DEFAULT 'info',
                event_type TEXT NOT NULL,
                message TEXT DEFAULT '',
                metadata TEXT DEFAULT '{}',
                raw_output TEXT DEFAULT ''
            )
        """)
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_correlation ON pipeline_logs(correlation_id)")
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_worker ON pipeline_logs(worker_name)")
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON pipeline_logs(timestamp)")
    return _conn


class PipelineLogger:
    """SQLite-backed listener for every pipeline event.

    Usage::

        plog = PipelineLogger()
        plog.log_step("corr-123", "core", "researcher", "info", "step_start", "Starting research")
        plog.log_tool_exec("corr-123", "core", "shell_exec", "ls -la", "file1\\nfile2")
        plog.log_output("corr-123", "core", "researcher", "Research complete: ...")

    The Web UI reads from ``pipeline_logs`` table for real-time diagnostics.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self._conn = _get_conn(db_path)

    def log_step(
        self,
        correlation_id: str,
        worker_name: str,
        stage: str,
        level: str,
        event_type: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Log a pipeline step/transition."""
        self._conn.execute(
            """INSERT INTO pipeline_logs
               (timestamp, correlation_id, worker_name, stage, level, event_type, message, metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                time.time(),
                correlation_id,
                worker_name,
                stage,
                level,
                event_type,
                message,
                json.dumps(metadata or {}),
            ),
        )

    def log_tool_exec(
        self,
        correlation_id: str,
        worker_name: str,
        tool_name: str,
        tool_args: str,
        tool_output: str,
    ) -> None:
        """Log a tool execution with its raw output."""
        self._conn.execute(
            """INSERT INTO pipeline_logs
               (timestamp, correlation_id, worker_name, level, event_type, message, raw_output)
               VALUES (?, ?, ?, 'info', 'tool_exec', ?, ?)""",
            (
                time.time(),
                correlation_id,
                worker_name,
                f"{tool_name}: {tool_args[:200]}",
                tool_output[:5000],
            ),
        )

    def log_output(
        self,
        correlation_id: str,
        worker_name: str,
        stage: str,
        output: str,
    ) -> None:
        """Log a worker's final stage output."""
        self._conn.execute(
            """INSERT INTO pipeline_logs
               (timestamp, correlation_id, worker_name, stage, level, event_type, raw_output)
               VALUES (?, ?, ?, ?, 'info', 'worker_output', ?)""",
            (
                time.time(),
                correlation_id,
                worker_name,
                stage,
                output[:10000],
            ),
        )

    def query_by_correlation(self, correlation_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Return all logs for a given correlation ID."""
        cursor = self._conn.execute(
            """SELECT * FROM pipeline_logs
               WHERE correlation_id = ?
               ORDER BY timestamp ASC
               LIMIT ?""",
            (correlation_id, limit),
        )
        return [_row_to_dict(row) for row in cursor.fetchall()]

    def query_by_worker(self, worker_name: str, limit: int = 50) -> list[dict[str, Any]]:
        """Return recent logs for a worker."""
        cursor = self._conn.execute(
            """SELECT * FROM pipeline_logs
               WHERE worker_name = ?
               ORDER BY timestamp DESC
               LIMIT ?""",
            (worker_name, limit),
        )
        return [_row_to_dict(row) for row in cursor.fetchall()]

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return the most recent log entries."""
        cursor = self._conn.execute(
            "SELECT * FROM pipeline_logs ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        )
        return [_row_to_dict(row) for row in cursor.fetchall()]


def prune_pipeline_logs(*, days: int, now: float | None = None) -> int:
    """Remove pipeline log rows past *days* (2026-11, FA-141): the swarm's
    pipeline telemetry kept every step of every task. It follows the swarm
    task retention (``swarm.task_retention_days``; 0 keeps everything)."""
    import time

    if days <= 0:
        return 0
    cutoff = (now if now is not None else time.time()) - days * 86400
    cur = _get_conn().execute("DELETE FROM pipeline_logs WHERE timestamp < ?", (cutoff,))
    return int(cur.rowcount or 0)


def forget_pipeline_logs(correlation_id: str) -> int:
    """Remove everything the log holds of one task (its correlation id): the
    task is deleted, and its workers' output with it. A log that was never
    written is not made. Raises when it cannot be read: the caller's delete
    is not done."""
    if not correlation_id or (_conn is None and not Path(_DEFAULT_DB).exists()):
        return 0
    cur = _get_conn().execute("DELETE FROM pipeline_logs WHERE correlation_id = ?", (correlation_id,))
    return int(cur.rowcount or 0)


def _row_to_dict(row: tuple) -> dict[str, Any]:
    cols = ["id", "timestamp", "correlation_id", "worker_name", "stage",
            "level", "event_type", "message", "metadata", "raw_output"]
    return dict(zip(cols, row))


# Module-level singleton
_pipeline_logger: PipelineLogger | None = None


def get_pipeline_logger() -> PipelineLogger:
    global _pipeline_logger
    if _pipeline_logger is None:
        _pipeline_logger = PipelineLogger()
    return _pipeline_logger


def close_pipeline_logger() -> None:
    """Close the module-level SQLite connection (process shutdown).

    The singleton connection previously lived for the whole process with no
    close path (audit B.10). Checkpoints the WAL so no -wal/-shm residue is
    left behind, then closes and clears both singletons so a later
    get_pipeline_logger() re-initializes cleanly.
    """
    global _conn, _pipeline_logger
    if _conn is not None:
        try:
            _conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:  # noqa: BLE001 — best-effort on shutdown
            pass
        try:
            _conn.close()
        except Exception:  # noqa: BLE001
            pass
        _conn = None
    _pipeline_logger = None
