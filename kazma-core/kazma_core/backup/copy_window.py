"""Is a copy still on its way? The one answer every restore drill asks
before it calls a missing copy a failure (2026-12-05).

The owner switched the encrypted cloud copy on, clicked Back Up Now and then
Prove a restore, as the page's own steps say, and the proof said FAIL 46/48:
the Postgres dump's snapshot reached the bucket eleven seconds after the
drill listed it (Back Up Now queues the dump as a separate task,
``native_pg_backup``), and the WAL archive's first encrypted copy is made by
the 15-minute maintenance sweep, which had not run since the switch-on.
Twenty minutes later the same drill passed 51/51. The copy was fine; the
drill was wrong, and a person following our steps got a false failure.

Every copy a drill reads back is written by a step that runs on its own:

* a universal backup's copies (``universal._snapshot_to_restic`` into the
  restic repositories, ``universal._offsite_sync`` for the zip) are made at
  the end of the backup, after its folder and manifest already say
  "complete" -- :func:`universal_copying`;
* a Postgres dump and its copies come from the durable task queue
  (``native_pg_backup``, retried by ``native_pg_offsite``) --
  :func:`pg_dump_copying`;
* the WAL archive's encrypted copy comes from the maintenance sweep
  (``wal_archive._push_encrypted``), and once at switch-on --
  :func:`wal_copying`.

Each answers ``""`` (nothing is on its way: a missing copy is a failure) or
why the copy may still be arriving, worded for the drill's detail. A drill
then says the check is unverified and still being copied
(``restore_drill._missing_copy``), and alerts nobody. Each window is bounded
(:data:`COPY_GRACE_S`, or the backup's own staleness rule): a copy that never
arrives is still a FAIL once the window has passed, and alerts.

The writers and the checks are enumerated from the source by
``tests/test_backup_copy_window.py`` (:data:`WRITERS`, :data:`CHECKS`): a new
step that writes a copy, or a drill check that reads one, must say which
window answers for it.

Blocking (settings, SQLite and folder reads): call it from a worker thread,
as every drill runs.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "CHECKS",
    "COPY_GRACE_S",
    "PG_COPY_TASKS",
    "UNIVERSAL_TASKS",
    "WINDOWS",
    "WRITERS",
    "pg_dump_copying",
    "universal_copying",
    "wal_copying",
]

#: The maintenance sweeps' cadence, in minutes
#: (``worker_bootstrap._COMMITMENT_GC_INTERVAL_MINUTES``, asserted equal by
#: the gate): the WAL archive's copy is made by one of them.
SWEEP_MINUTES = 15

#: How long a copy may still be on its way: three sweeps. One for the next
#: sweep to start after the step that made the copy needed (the switch-on,
#: a dump), one for the forty sweeps ahead of the WAL archive's in that pass
#: and the upload itself (a first copy sends the whole archive), and one
#: more for a pass that found the repository busy with a backup's copy
#: (``restic_repo.BUSY``: the WAL copy never waits; the next sweep sends it).
#: A Postgres dump and its upload fit in it with room (minutes, on the
#: owner's 1.7 GB database). Past it a missing copy is a FAIL, as before.
COPY_GRACE_S = 3 * SWEEP_MINUTES * 60

#: The durable tasks that write a Postgres dump and its copies: the dump
#: (copied at once) and the retry of a copy that failed.
PG_COPY_TASKS = ("native_pg_backup", "native_pg_offsite")
#: The durable task that runs the scheduled universal backup (its copies at
#: its end). Back Up Now runs it in this process instead
#: (``universal._backup_progress``).
UNIVERSAL_TASKS = ("universal_backup",)

#: A backup's folder is named by the second it began (``ts``), a little
#: before its progress says it started (``started_ts``).
_START_SLACK_S = 120

#: Each window, by the name :data:`WRITERS` and :data:`CHECKS` use.
WINDOWS = ("universal", "pg_dump", "wal")

#: Every step that writes a copy a drill reads back, as
#: ``(file, function) -> window`` -- or ``"none: <why>"`` for a copy no drill
#: reads. The gate finds every call that writes a copy (a restic backup, a
#: provider's upload) in Kazma's source and requires it here.
WRITERS: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/backup/universal.py", "_snapshot_to_restic"): "universal",
    ("kazma-core/kazma_core/backup/universal.py", "_offsite_sync"): "universal",
    ("kazma-core/kazma_core/memory/worker_bootstrap.py", "_snapshot_pg_to_restic"): "pg_dump",
    ("kazma-core/kazma_core/backup/wal_archive.py", "_push_encrypted"): "wal",
    ("kazma-core/kazma_core/backup/wal_archive.py", "_push_offsite"):
        "none: the WAL archive's plain copy (the provider's pgwal-* files) is read back by no drill",
}

#: Every drill check that fails when a copy is missing, and the window that
#: answers first. ``restore_drill`` fails these only through
#: ``_missing_copy`` (the gate reads its source).
CHECKS: dict[str, str] = {
    "cloud:generation": "universal",
    "cloud:current": "universal",
    "cloud:postgres": "pg_dump",
    "cloud:wal_archive": "wal",
    "offsite:object": "universal",
    "backup:newest": "universal",
}


def _minutes(seconds: float) -> int:
    return max(0, int(seconds // 60))


def _open_tasks(task_types: tuple[str, ...], *, since: float,
               statuses: tuple[str, ...] = ("pending", "processing")) -> list[dict[str, Any]]:
    """The durable queue's tasks of *task_types* still waiting or running,
    queued at or after *since*: ``[{task_type, status, created_at}]``. Read
    only. A queue that cannot be read is said (WARNING) and answers none:
    the drill then judges the copy as it finds it."""
    from kazma_core.paths import memory_ops_db

    path = Path(memory_ops_db(create=False))
    if not path.is_file() or not task_types or not statuses:
        return []
    from kazma_core.db.sqlite_session import connect_read_only

    kinds = ",".join("?" for _ in task_types)
    states = ",".join("?" for _ in statuses)
    try:
        conn = connect_read_only(str(path), check_same_thread=False)
        try:
            rows = conn.execute(
                f"SELECT task_type, status, created_at FROM memory_task_queue "  # nosec B608 - placeholders only
                f"WHERE task_type IN ({kinds}) AND status IN ({states}) AND created_at >= ? "
                "ORDER BY created_at DESC LIMIT 20",
                (*task_types, *statuses, float(since)),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        if "no such table" in str(exc):
            return []
        logger.warning("[copy-window] the task queue could not be read: %s", type(exc).__name__)
        return []
    return [{"task_type": r[0], "status": r[1], "created_at": float(r[2] or 0.0)} for r in rows]


def universal_copying(generation: int, now: float | None = None) -> str:
    """Why the universal backup *generation* (its folder's name, the epoch
    it began) may still be on its way into its copies, or "".

    Its copies are made at the end of the very backup that wrote it, after
    its manifest says complete: it is on its way while that backup runs --
    here, its progress names a start within a moment of *generation* and is
    not stale (``universal.backup_progress_is_stale``, 30 min), or in the
    queue, a ``universal_backup`` task queued before it is still running
    (within :data:`COPY_GRACE_S`). A backup that finished and left no copy,
    or a folder no running backup is writing, is not on its way."""
    if generation <= 0:
        return ""
    now = time.time() if now is None else now
    from kazma_core.backup import universal

    progress = universal.get_backup_progress()
    started = progress.get("started_ts")
    if (progress.get("phase") not in ("idle", "done", "error", None)
            and isinstance(started, (int, float))
            and generation <= started <= generation + _START_SLACK_S
            and not universal.backup_progress_is_stale(progress)):
        return (f"the backup {generation} is still running "
                f"({progress.get('phase')}, {_minutes(now - started)} min in)")
    for task in _open_tasks(UNIVERSAL_TASKS, since=now - COPY_GRACE_S, statuses=("processing",)):
        if task["created_at"] <= generation + _START_SLACK_S:
            return f"the scheduled backup that made {generation} is still running"
    return ""


def _newest_local_dump() -> int:
    """The epoch of the newest Postgres dump here (``pg_shared_<epoch>.dump``),
    or 0."""
    from kazma_core.db.pg_backup import pg_backup_dir

    newest = 0
    for dump in Path(pg_backup_dir()).glob("pg_shared_*.dump"):
        stem = dump.name[len("pg_shared_"):-len(".dump")]
        if stem.isdigit() and dump.is_file():
            newest = max(newest, int(stem))
    return newest


def pg_dump_copying(cloud_newest: int = 0, now: float | None = None) -> str:
    """Why the newest Postgres dump may still be on its way into the copy
    whose newest dump is *cloud_newest* (its epoch; 0 for none), or "".

    On its way while a dump or a retry of its copy waits or runs in the
    durable queue (:data:`PG_COPY_TASKS`, queued within
    :data:`COPY_GRACE_S`: Back Up Now queues the dump beside the backup), or
    while the newest dump here is newer than the copy's newest and younger
    than :data:`COPY_GRACE_S`."""
    now = time.time() if now is None else now
    tasks = _open_tasks(PG_COPY_TASKS, since=now - COPY_GRACE_S)
    if tasks:
        task = tasks[0]
        return (f"a Postgres dump ({task['task_type']}) is {'running' if task['status'] == 'processing' else 'queued'}, "
                f"queued {_minutes(now - task['created_at'])} min ago")
    try:
        newest = _newest_local_dump()
    except OSError:
        logger.warning("[copy-window] the Postgres dumps could not be listed", exc_info=True)
        return ""
    if newest > cloud_newest and 0 <= now - newest < COPY_GRACE_S:
        return f"the newest dump here was made {_minutes(now - newest)} min ago and is being copied"
    return ""


def wal_copying(now: float | None = None) -> str:
    """Why the WAL archive's encrypted copy may still be on its way, or "".

    On its way when the encrypted copy was switched on less than
    :data:`COPY_GRACE_S` ago (``encrypted_cloud.switched_on_at``) and no good
    copy of the archive has been made since (``encrypted_cloud.WAL_COPY_KEY``):
    switching on sends it at once, and the sweep every 15 minutes after.
    A copy since the switch-on that failed (not one Kazma's own stop cut
    short) has not "not finished": it failed, and closes the window too.
    A switch-on whose time is not known opens no window."""
    from kazma_core.backup import encrypted_cloud

    now = time.time() if now is None else now
    switched = encrypted_cloud.switched_on_at()
    if switched <= 0 or not 0 <= now - switched < COPY_GRACE_S:
        return ""
    record = encrypted_cloud.last_record(encrypted_cloud.WAL_COPY_KEY) or {}
    try:
        recorded_at = float(record.get("at") or 0)
    except (TypeError, ValueError):
        recorded_at = 0.0
    if recorded_at >= switched and (record.get("ok") or not record.get("interrupted")):
        return ""
    return (f"the encrypted copy was switched on {_minutes(now - switched)} min ago and the WAL archive's "
            "first copy has not finished yet")
