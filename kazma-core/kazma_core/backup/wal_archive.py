"""WAL archiving and point-in-time restore (resilience plan A2).

Postgres is dumped every 6 hours (``native_pg_backup``), so a lost disk could
cost up to 6 hours of chats, settings and checkpoints. With write-ahead-log
archiving every change since the last base backup is kept, and a restore can
stop at any minute.

* ``kazma setup postgres`` turns it on (:func:`archive_command`,
  :func:`prepare_steps`): ``archive_mode = on``, ``archive_timeout = 300`` (a
  segment at least every 5 minutes while anything is written), each finished
  segment copied into the archive folder with the OS's own copy (the server
  runs as its own service account, which cannot run Kazma's Python). A copy
  that fails fails the command, so Postgres keeps the segment and tries again.
* A weekly base backup (:func:`_base_backup`, ``pg_basebackup -Ft -z -X fetch``
  into ``<data dir>/backups/pg/base/<epoch>``), two kept, and the archived
  WAL older than the older one pruned (:func:`prune`).
* Offsite (:func:`_push_offsite`): new segments and each new base backup go to
  the configured backup provider (the same one the universal backup uses),
  named ``pgwal-<segment>`` and ``pgbase-<epoch>.tar.gz``.
* The maintenance sweep "WAL archive" (:func:`wal_sweep`): the archiver's own
  numbers (``pg_stat_archiver``). A failing archiver pages
  ``backup.wal_archive_stale``. When those numbers are empty or were reset
  (no last archived time, or a zero archive count since ``stats_reset``,
  which crash recovery does), the sweep reads the newest finished segment's
  modification time in the archive folder before it calls the archive stale.
  The folder is the data folder's ``postgres-<major>/wal_archive``
  (``kazma_core.data_folder``), or the record's absolute path when no data
  folder is chosen. The page names which of the two it used. Listing that
  folder on the event loop is refused; the sweep runs through
  ``asyncio.to_thread``. The sweep also takes the weekly base backup when
  one is due and pushes offsite.
* :func:`restore_to` lays a base backup and the WAL up to a time into a new
  data folder and says how to start it: the live database is never touched.

Each Postgres major has its own archive folder, base backups and offsite
names (2026-11-13, ``postgres_upgrade``). A new major numbers its WAL
segments from the start again on the same timeline, so beside an older
major's base backup the retention prune took every segment of the new one
for older than that backup's start and removed it, and the offsite names
collided. The record names the folders (``base_backup_dir``,
``offsite_tag``); an install made before 18 keeps the folders it has. A
restore to a time before an upgrade reads the server it replaced
(``previous`` in the record): its archive, its base backups, its binaries.

Every function blocks: off the loop. Nothing happens on an install whose
setup record names no WAL archive (``kazma setup postgres`` was not run).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

from kazma_core.child_stop import StoppedByKazma, ended_by_kazmas_stop

logger = logging.getLogger(__name__)

__all__ = [
    "archive_command",
    "archive_dir_for",
    "default_archive_dir",
    "prepare_steps",
    "prune",
    "restore_to",
    "wal_sweep",
]

#: No segment archived for this long while the server writes: a page.
STALE_AFTER_S = 15 * 60.0
#: A base backup is taken this often; two are kept.
BASE_EVERY_S = 7 * 86400.0
BASE_KEEP = 2
_SEGMENT = re.compile(r"^[0-9A-F]{24}$")
_START = re.compile(r"START WAL LOCATION: [0-9A-F/]+ \(file ([0-9A-F]{24})\)")


# -- setting it up ------------------------------------------------------------------------


def default_archive_dir(platform: Any, major: int | None = None) -> Path:
    """Where *major*'s server copies finished segments: a folder its service
    account may write and Kazma's account may read and prune. One per major
    (an install made before 18 keeps the folder its record names)."""
    from kazma_core.postgres_service import PG_MAJOR

    major = major or PG_MAJOR
    if platform.os == "windows":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "Kazma" / f"pg_wal_archive-{major}"
    if platform.os == "debian":
        return Path(f"/var/lib/postgresql/{major}/wal_archive")
    if platform.os == "fedora":
        return Path(f"/var/lib/pgsql/{major}/wal_archive")
    from kazma_core.paths import data_dir

    return data_dir() / "backups" / "pg" / f"wal-{major}"     # macOS: the server runs as this account


def default_base_dir(major: int | None = None) -> Path:
    """Where *major*'s base backups go (one folder per major)."""
    from kazma_core.paths import data_dir
    from kazma_core.postgres_service import PG_MAJOR

    return data_dir() / "backups" / "pg" / f"base-{major or PG_MAJOR}"


def offsite_tag(major: int | None = None) -> str:
    """What *major*'s offsite names carry after ``pgwal-``/``pgbase-``."""
    from kazma_core.postgres_service import PG_MAJOR

    return f"pg{major or PG_MAJOR}-"


def archive_command(platform: Any, archive_dir: Path) -> str:
    """The ``archive_command`` for *platform*: the OS's copy, a temporary name
    and a rename, so a half-copied segment is never taken for a whole one."""
    d = str(archive_dir) if platform.os == "windows" else Path(archive_dir).as_posix()
    if platform.os == "windows":
        return f'copy /Y "%p" "{d}\\%f.part" && move /Y "{d}\\%f.part" "{d}\\%f"'
    return f'cp "%p" "{d}/%f.part" && chmod 660 "{d}/%f.part" && mv "{d}/%f.part" "{d}/%f"'


def prepare_steps(platform: Any, archive_dir: Path) -> list[Any]:
    """Create the archive folder with the rights the server and Kazma need."""
    from kazma_core.postgres_service import Step

    d = str(archive_dir) if platform.os == "windows" else Path(archive_dir).as_posix()
    if platform.os == "windows":
        user = os.environ.get("USERNAME") or ""
        grants = ["/grant", "*S-1-5-20:(OI)(CI)M"]          # NETWORK SERVICE: the server
        if user:
            grants += ["/grant", f"{user}:(OI)(CI)M"]       # Kazma's account: read and prune
        # Python makes the folder: `cmd /c ... mkdir <d>` read an `&` in the
        # path as a second command (SonarCloud review, 2026-11-16).
        return [Step("Create the WAL archive folder",
                     (sys.executable, "-P", "-c", "import os, sys; os.makedirs(sys.argv[1], exist_ok=True)", d),
                     admin=True),
                Step("", ("icacls", d, "/inheritance:r", *grants, "/grant", "*S-1-5-32-544:(OI)(CI)F"),
                     admin=True)]
    if platform.os in ("debian", "fedora"):
        user = os.environ.get("SUDO_USER") or os.environ.get("USER") or ""
        steps = [Step("Create the WAL archive folder",
                      ("sudo", "install", "-d", "-o", "postgres", "-g", "postgres", "-m", "2770", d), admin=True)]
        if user and user != "root":
            steps.append(Step("Let Kazma's account read and prune it",
                              ("sudo", "usermod", "-aG", "postgres", user), admin=True))
        return steps
    return [Step("Create the WAL archive folder", ("mkdir", "-p", d))]


# -- what the server says ----------------------------------------------------------------------


def archiver_status(dsn: str) -> dict[str, Any]:
    """``pg_stat_archiver`` and ``archive_mode``, read with Kazma's own sign-in."""
    import psycopg

    with psycopg.connect(dsn, connect_timeout=5, autocommit=True) as conn:
        mode = conn.execute("SHOW archive_mode").fetchone()[0]
        row = conn.execute(
            "SELECT archived_count, last_archived_wal, extract(epoch FROM last_archived_time), "
            "failed_count, last_failed_wal, extract(epoch FROM last_failed_time), "
            "extract(epoch FROM stats_reset) FROM pg_stat_archiver"
        ).fetchone()
    return {
        "mode": mode, "archived_count": int(row[0] or 0), "last_archived_wal": row[1],
        "last_archived_at": float(row[2]) if row[2] is not None else None,
        "failed_count": int(row[3] or 0), "last_failed_wal": row[4],
        "last_failed_at": float(row[5]) if row[5] is not None else None,
        "stats_reset_at": float(row[6]) if row[6] is not None else None,
    }


def _absolute_dir(value: Any) -> Path | None:
    """An absolute path named by *value*, or None when it is empty or relative."""
    if not isinstance(value, (str, Path)):
        return None
    text = str(value).strip()
    if not text:
        return None
    path = Path(text)
    return path if path.is_absolute() else None


def archive_dir_for(record: dict[str, Any] | None = None) -> Path | None:
    """The absolute folder finished segments are copied into, or None.

    A chosen data folder wins: ``<folder>/postgres-<major>/wal_archive``.
    Otherwise the setup record's absolute ``wal_archive_dir``. A relative
    path is refused, because reading it would use the working directory.
    """
    from kazma_core.data_folder import Layout, chosen
    from kazma_core.postgres_service import PG_MAJOR, read_record

    if record is None:
        record = read_record().get("postgres") or {}
    if not isinstance(record, dict):
        record = {}
    folder = chosen()
    if folder is not None:
        try:
            major = int(record.get("major") or PG_MAJOR)
        except (TypeError, ValueError):
            major = PG_MAJOR
        path = Layout(Path(folder)).wal_archive(major)
        if path.is_absolute():
            return path
    return _absolute_dir(record.get("wal_archive_dir"))


def archive_set_up() -> bool:
    """Whether this install archives its database's WAL, as the sweep does:
    Postgres is the database and an archive folder is named. Never raises
    (a record or a database address that cannot be read: False)."""
    try:
        from kazma_core.db.backend import get_database_url

        dsn = get_database_url() or ""
        return dsn.startswith(("postgres://", "postgresql://")) and archive_dir_for() is not None
    except (OSError, ValueError, RuntimeError, TypeError):
        logger.debug("[backup] whether a WAL archive is set up could not be read", exc_info=True)
        return False


def _refuse_on_the_event_loop() -> None:
    """A directory listing on the server loop stalls every chat.

    ``asyncio.get_running_loop`` raises when this thread has no loop, which
    is the worker ``asyncio.to_thread`` runs the sweep on. A loop that is
    running is the server's: refuse before any folder is opened.
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(
        "reading the WAL archive folder blocks the event loop; call it through asyncio.to_thread"
    )


def _archiver_failing(status: dict[str, Any]) -> bool:
    """True when ``last_failed_at`` is set and newer than ``last_archived_at``.

    The same comparison the sweep used before the folder was consulted.
    ``failed_count`` is the server's own tally; the page follows the two
    timestamps, including when the count was not read.
    """
    failed_at = status.get("last_failed_at")
    done_at = status.get("last_archived_at")
    return bool(failed_at) and (not done_at or failed_at > done_at)


def _statistics_untrusted(status: dict[str, Any]) -> bool:
    """True when the view is empty, or the count restarted at a stats reset.

    No last archived time, or ``archived_count`` is 0 and ``stats_reset`` is
    set (PostgreSQL 18 clears both on crash recovery). A last archived time
    with no reset marker stays trusted, including when the count was not read.
    """
    if status.get("last_archived_at") is None:
        return True
    return status.get("archived_count") == 0 and status.get("stats_reset_at") is not None


def _newest_segment_mtime(archive_dir: Path) -> float | None:
    """Modification time of the newest finished segment, or None.

    A ``.part`` copy still in progress and a ``.backup`` history file are
    not segments. The witness is the latest modification time, not the
    highest name: a crash can leave an older name rewritten later.
    """
    _refuse_on_the_event_loop()
    newest: float | None = None
    for path in archive_dir.iterdir():
        if not path.is_file() or _SEGMENT.fullmatch(path.name) is None:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    return newest


def _folder_witness(archive_dir: Path) -> tuple[float | None, str]:
    """The newest finished segment's mtime, and why there is none.

    A relative path is not opened. ``OSError`` from the listing is a note
    the page carries; one file vanishing between the listing and its stat
    is skipped inside :func:`_newest_segment_mtime`.
    """
    if not archive_dir.is_absolute():
        return None, "no archive folder is recorded"
    _refuse_on_the_event_loop()
    try:
        if not archive_dir.is_dir():
            return None, "the archive folder is missing"
        mtime = _newest_segment_mtime(archive_dir)
    except OSError:
        return None, "the archive folder could not be read"
    if mtime is None:
        return None, "the archive folder has no finished segment"
    return mtime, ""


def archive_problem(
    status: dict[str, Any],
    now: float | None = None,
    *,
    archive_dir: Path | str | None = None,
) -> str | None:
    """Why the archive is not current, in words, or None.

    *archive_dir* is read only when the statistics are empty or were reset.
    Omit it to judge from the statistics alone: no folder is opened. The
    words name which source decided.
    """
    now = time.time() if now is None else now
    stats = "judged from the server's archive statistics (pg_stat_archiver)"
    folder_src = "judged from the newest segment in the archive folder"
    if status.get("mode") != "on":
        return f"archive_mode is off: the server keeps no WAL; {stats}"
    if _archiver_failing(status):
        return f"the last copy failed (segment {status.get('last_failed_wal')}); {stats}"
    done_at = status.get("last_archived_at")
    if _statistics_untrusted(status) and archive_dir is not None:
        mtime, note = _folder_witness(archive_dir if isinstance(archive_dir, Path) else Path(archive_dir))
        if mtime is not None:
            age = now - mtime
            if age > STALE_AFTER_S:
                minutes = int(age // 60)
                return f"no segment archived for {minutes} minutes; {folder_src}"
            return None
        if done_at is None:
            return f"nothing has been archived yet; {note}; {stats}"
    if done_at is None:
        return f"nothing has been archived yet; {stats}"
    if now - done_at > STALE_AFTER_S:
        minutes = int((now - done_at) // 60)
        return f"no segment archived for {minutes} minutes; {stats}"
    return None


# -- base backups and retention -------------------------------------------------------------------


def _base_root(record: dict[str, Any] | None = None) -> Path:
    """The record's base-backup folder; with none named, the one every
    install used before 18."""
    if record and record.get("base_backup_dir"):
        return Path(record["base_backup_dir"])
    from kazma_core.paths import data_dir

    return data_dir() / "backups" / "pg" / "base"


def _base_backups(root: Path | None = None) -> list[Path]:
    """Finished base backups, newest first (a folder named by its epoch with
    a ``base.tar.gz``)."""
    root = root or _base_root()
    found = [p for p in root.iterdir() if p.is_dir() and p.name.isdigit() and (p / "base.tar.gz").is_file()] \
        if root.is_dir() else []
    return sorted(found, key=lambda p: int(p.name), reverse=True)


def _start_segment(base: Path) -> str | None:
    """The first WAL segment a base backup needs (its ``backup_label``)."""
    try:
        with tarfile.open(base / "base.tar.gz", "r:gz") as tar:
            member = tar.extractfile("backup_label")
            label = member.read().decode("utf-8", "replace") if member else ""
    except (OSError, tarfile.TarError, KeyError):
        return None
    found = _START.search(label)
    return found.group(1) if found else None


def _base_backup(record: dict[str, Any], superuser_password: str, *, run=subprocess.run,
                now: float | None = None, root: Path | None = None) -> Path:
    """Take a base backup (``pg_basebackup -Ft -z -X fetch``) and keep BASE_KEEP."""
    now = time.time() if now is None else now
    root = root or _base_root()
    target = root / str(int(now))
    partial = root / f"{int(now)}.partial"
    root.mkdir(parents=True, exist_ok=True)
    exe = str(Path(record["bin_dir"]) / ("pg_basebackup.exe" if record["os"] == "windows" else "pg_basebackup"))
    argv = [exe, "-h", "127.0.0.1", "-p", str(record["port"]), "-U", "postgres",
            "-D", str(partial), "-Ft", "-z", "-X", "fetch", "-c", "fast", "--no-password"]
    from kazma_core.security.child_env import tool_child_env

    env = {**tool_child_env(), "PGPASSWORD": superuser_password}
    done = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3600, check=False, env=env)
    if done.returncode != 0:
        shutil.rmtree(partial, ignore_errors=True)
        said = ((done.stderr or done.stdout or "").strip().splitlines() or [""])[-1][:300]
        if ended_by_kazmas_stop(done.returncode):
            raise StoppedByKazma(f"pg_basebackup was stopped by Kazma's own stop: {said}")
        raise RuntimeError(f"pg_basebackup exited {done.returncode}: {said}")
    partial.rename(target)
    for old in _base_backups(root)[BASE_KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def prune(archive_dir: Path, root: Path | None = None) -> int:
    """Remove archived segments older than the oldest kept base backup needs."""
    kept = _base_backups(root)
    if len(kept) < 1:
        return 0
    first = _start_segment(kept[-1])
    if not first:
        return 0
    removed = 0
    for path in archive_dir.iterdir() if archive_dir.is_dir() else []:
        name = path.name
        if _SEGMENT.match(name) and name[8:] < first[8:] and name[:8] == first[:8]:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


# -- offsite -----------------------------------------------------------------------------------------


_PUSHED_KEY = "backups.pg.wal_offsite_pushed"


def _push_offsite(archive_dir: Path, *, root: Path | None = None, provider: Any = None,
                 pushed: set[str] | None = None, tag: str = "") -> dict[str, Any]:
    """Send the segments and base backups not yet offsite. Returns what it
    did. *tag* (the record's ``offsite_tag``) keeps one major's names apart
    from another's.

    With the encrypted cloud copy switched on (``encrypted_cloud.covers_wal``,
    the rule ``universal.plain_copy_configured`` asks too), the archive goes
    there, encrypted (:func:`_push_encrypted`), and nothing goes plain: not
    when that copy fails, not while it has no bucket. A switch that cannot be
    read raises: nothing is sent.

    Otherwise the copy is plain (the provider stores the files as they are),
    so it asks the one rule every plain copy asks first
    (``universal._plain_copy_refused``, decision N10): once the install holds
    several people's spaces nothing is sent; restic's encrypted copy is the
    way off the machine then."""
    from kazma_core.backup.encrypted_cloud import covers_wal
    from kazma_core.backup.universal import _plain_copy_refused
    from kazma_core.eventloop import run_coroutine_sync

    if covers_wal():
        return _push_encrypted(archive_dir, root=root, tag=tag)
    refused = _plain_copy_refused()
    if refused:
        logger.warning("[backup] WAL archive offsite copy: %s", refused)
        return {"ok": False, "refused": "plain_copy", "error": refused, "sent": 0}
    if provider is None:
        from kazma_core.backup.cloud_sync import get_sync_provider

        provider = get_sync_provider()
    if provider is None:
        return {"ok": True, "skipped": "no offsite provider"}
    if pushed is None:
        from kazma_core.config_store import get_config_store

        pushed = set(get_config_store().get(_PUSHED_KEY, []) or [])
    todo: list[tuple[Path, str]] = []
    for path in sorted(archive_dir.iterdir()) if archive_dir.is_dir() else []:
        if _SEGMENT.match(path.name) and f"pgwal-{tag}{path.name}" not in pushed:
            todo.append((path, f"pgwal-{tag}{path.name}"))
    for base in _base_backups(root):
        name = f"pgbase-{tag}{base.name}.tar.gz"
        if name not in pushed:
            todo.append((base / "base.tar.gz", name))
    sent, failed = [], []
    for local, remote in todo:
        result = run_coroutine_sync(provider.upload_file(local, remote), name="kazma-wal-offsite")
        (sent if result.get("ok") else failed).append(remote)
        if not result.get("ok"):
            break                         # keep the order: the next pass starts here
    pushed.update(sent)
    live = {f"pgwal-{tag}{p.name}" for p in archive_dir.iterdir()} if archive_dir.is_dir() else set()
    live |= {f"pgbase-{tag}{b.name}.tar.gz" for b in _base_backups(root)}
    from kazma_core.config_store import get_config_store

    get_config_store().set(_PUSHED_KEY, sorted(pushed & live), category="backups")
    return {"ok": not failed, "sent": len(sent), "failed": failed[:1]}


#: What a copy of the archive leaves out: a segment Kazma's archive command
#: is still copying in (``<segment>.part``, renamed when whole). Everything
#: else in the archive goes: the ``.history`` and ``.backup`` files a restore
#: across a timeline needs, and Postgres's own ``<segment>.partial`` (the last
#: segment of a timeline that ended in a promotion or a point-in-time
#: restore). A base backup being taken (``<epoch>.partial``) is left out by
#: copying the finished base backups' own folders (:func:`_base_backups`),
#: never their root, not by a pattern that would match those files too.
_ENCRYPTED_EXCLUDES = ("*.part",)


def _wal_mark(archive_dir: Path, root: Path | None) -> dict[str, Any]:
    """What the archive holds now: its newest finished segment and its base
    backups' names. Segments are named in the order they are written, a new
    timeline's higher, so the newest one says what is new."""
    segments = sorted(p.name for p in archive_dir.iterdir() if _SEGMENT.match(p.name)) \
        if archive_dir.is_dir() else []
    return {"segment": segments[-1] if segments else "", "bases": sorted(b.name for b in _base_backups(root))}


def _push_encrypted(archive_dir: Path, *, root: Path | None = None, tag: str = "") -> dict[str, Any]:
    """Copy the archive and its base backups into the encrypted cloud copy's
    restic repository, when anything is new since its last good copy: one
    snapshot of the archive folder and each finished base backup's folder
    (tags ``pgwal``), deduplicated by restic, so
    each copy adds only what changed and the newest snapshot alone holds
    everything a point-in-time restore needs (every segment since the older
    base backup, both base backups). The newest ``backups.offsite.keep``
    snapshots are kept (``encrypted_cloud.snapshots_to_forget``).

    A copy into the repository Kazma is using for a backup's copy does not
    wait for it (the maintenance sweeps run one after another): the next
    sweep sends it. A failed copy is said (WARNING, alert
    ``backup.restic_snapshot_failed``) and never falls back to the plain
    copy; the archive stays here and the next sweep tries again."""
    from kazma_core.backup import encrypted_cloud, restic_repo

    out: dict[str, Any] = {"via": "encrypted", "sent": 0}
    repo = encrypted_cloud.repo_for_backup()
    if not repo:
        _dest, problem = encrypted_cloud.destination()
        # Said on the page (no_destination) and by every universal backup.
        return {**out, "ok": False, "skipped": f"the encrypted cloud copy has no bucket ({problem or 'unread'})"}
    if not restic_repo.restic_available():
        return {**out, "ok": False, "error": "restic is not installed"}
    password, _ = restic_repo.ensure_password()
    if not password:
        restic_repo.alert_missing_password("the WAL archive's encrypted copy")
        return {**out, "ok": False, "error": "no restic passphrase"}
    base_root = root or _base_root()
    mark = _wal_mark(archive_dir, base_root)
    if not mark["segment"] and not mark["bases"]:
        return {**out, "ok": True}
    before = encrypted_cloud.last_record(encrypted_cloud.WAL_COPY_KEY) or {}
    # A good copy from before the last switch-on is not this switch-on's: it
    # is made again (restic sends only what the repository lacks), so the
    # record says the copy is current from the moment it is
    # (copy_window.wal_copying, the drill's window).
    try:
        current = float(before.get("at") or 0) >= encrypted_cloud.switched_on_at()
    except (TypeError, ValueError):
        current = False
    if before.get("ok") and current and before.get("repo") == repo \
            and before.get("segment") == mark["segment"] and before.get("bases") == mark["bases"]:
        return {**out, "ok": True}
    paths = [str(archive_dir)] + [str(base) for base in _base_backups(base_root)]
    tags = ["kazma", "pgwal"] + ([f"pgwal-{tag.rstrip('-')}"] if tag.rstrip("-") else [])
    res = restic_repo.backup(repo, password, paths, tags=tags, excludes=list(_ENCRYPTED_EXCLUDES), wait=False)
    if res.skipped == restic_repo.BUSY:
        return {**out, "ok": True, "busy": True}
    if not res.ok or res.skipped:
        error = res.error or res.skipped
        encrypted_cloud.record_copy(encrypted_cloud.WAL_COPY_KEY, False, error=error,
                                    interrupted=res.interrupted, repo=repo)
        if res.interrupted:
            logger.info("[backup] WAL archive's encrypted copy: %s", error[:200])
        else:
            logger.warning("[backup] the WAL archive's encrypted copy failed: %s", error[:200])
            from kazma_core.observability.ops_alerts import alert

            alert("backup.restic_snapshot_failed", "The cloud restic repository missed a snapshot.",
                  f"The database's WAL archive was not copied: {error[:300]} The archive stays on "
                  "this machine (point-in-time restore here is not affected) and the next sweep "
                  "(15 min) tries again; nothing is sent unencrypted.",
                  severity="warn", cooldown_s=12 * 3600)
        return {**out, "ok": False, "error": error[:300]}
    new_segments = 0
    if archive_dir.is_dir():
        new_segments = sum(1 for p in archive_dir.iterdir() if _SEGMENT.match(p.name)
                           and (not before.get("ok") or p.name > str(before.get("segment") or "")))
    new_bases = len(set(mark["bases"]) - set((before.get("bases") or []) if before.get("ok") else []))
    snapshot = str(res.detail.get("snapshot_id") or "")
    encrypted_cloud.record_copy(encrypted_cloud.WAL_COPY_KEY, True, repo=repo, snapshot_id=snapshot, **mark)
    logger.info("[backup] WAL archive copied, encrypted, to the cloud: snapshot %s (%d new segment(s), "
                "%d new base backup(s))", snapshot or "(no id)", new_segments, new_bases)
    return {**out, "ok": True, "sent": new_segments + new_bases, "snapshot_id": snapshot}


def push_encrypted_now() -> dict[str, Any]:
    """The WAL archive's encrypted copy, now: run once when the encrypted
    cloud copy is switched on (Settings -> Backup), so the copy is there in
    minutes and not at the next sweep (2026-12-05: the owner's restore proof
    right after the switch-on failed on a WAL copy no sweep had made yet).

    Blocking (restic, the archive folder): the route runs it in a worker
    thread, in the background, after its answer. Asks the switch again
    first: switched off meanwhile, nothing goes (and never plain). A copy
    that fails is said by :func:`_push_encrypted` (WARNING, alert
    ``backup.restic_snapshot_failed``); a store, file or process failure that
    stops it is said here, the same way, and answered, not raised. Anything
    else (a programming error) raises, and ``spawn_background`` logs it with
    the task's name."""
    from kazma_core.backup.encrypted_cloud import covers_wal
    from kazma_core.db.pg_helpers import store_errors

    try:
        if not archive_set_up():
            return {"ok": True, "skipped": "no WAL archive here"}
        if not covers_wal():
            return {"ok": True, "skipped": "the encrypted cloud copy is off"}
        from kazma_core.postgres_service import read_record

        record = read_record().get("postgres") or {}
        archive_dir = archive_dir_for(record)
        if archive_dir is None:
            return {"ok": True, "skipped": "no WAL archive here"}
        out = _push_encrypted(archive_dir, root=_base_root(record), tag=str(record.get("offsite_tag") or ""))
    except (subprocess.SubprocessError, *store_errors()) as exc:
        logger.warning("[backup] the WAL archive's first encrypted copy failed", exc_info=True)
        from kazma_core.observability.ops_alerts import alert

        alert("backup.restic_snapshot_failed", "The cloud restic repository missed a snapshot.",
              "The database's WAL archive was not copied when the encrypted cloud copy was switched on "
              f"({type(exc).__name__}). The archive stays on this machine (point-in-time restore here is "
              "not affected) and the next sweep (15 min) tries again; nothing is sent unencrypted.",
              severity="warn", cooldown_s=12 * 3600)
        return {"ok": False, "error": type(exc).__name__}
    if out.get("busy"):
        logger.info("[backup] the WAL archive's first encrypted copy waits for a backup's copy: "
                    "the next sweep (15 min) sends it")
    elif out.get("ok"):
        logger.info("[backup] the WAL archive's encrypted copy at switch-on: %s", json.dumps(out))
    else:
        # restic's own failure is also said (and alerted) by _push_encrypted;
        # no restic or no bucket return quietly there, so all are said here.
        logger.warning("[backup] the WAL archive's first encrypted copy was not made: %s; the next "
                       "sweep (15 min) tries again", str(out.get("error") or out.get("skipped") or "")[:300])
    return out


# -- the sweep -----------------------------------------------------------------------------------------


def _superuser_password() -> str:
    from kazma_core.paths import user_home

    try:
        return (user_home() / "postgres_superuser.pass").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def wal_sweep(now: float | None = None) -> str:
    """The maintenance sweep "WAL archive" (see the module docstring)."""
    from kazma_core.db.backend import get_database_url
    from kazma_core.postgres_service import read_record

    record = read_record().get("postgres") or {}
    archive_dir = archive_dir_for(record)
    dsn = get_database_url() or ""
    if archive_dir is None or not dsn.startswith(("postgres://", "postgresql://")):
        return "not set up"
    now = time.time() if now is None else now
    import psycopg

    from kazma_core.observability.ops_alerts import alert

    try:
        status = archiver_status(dsn)
    except (psycopg.Error, OSError) as exc:
        return f"not read ({type(exc).__name__})"
    problem = archive_problem(status, now, archive_dir=archive_dir)
    if problem:
        logger.warning("[backup] WAL archive: %s", problem)
        alert("backup.wal_archive_stale", "The database's WAL archive is not current",
              f"{problem}. Point-in-time restore covers only up to the last archived segment.",
              severity="warn", cooldown_s=6 * 3600.0)
    root = _base_root(record)
    newest = _base_backups(root)
    if not newest or now - int(newest[0].name) >= BASE_EVERY_S:
        password = _superuser_password()
        if password:
            try:
                base = _base_backup(record, password, now=now, root=root)
                logger.info("[backup] base backup taken: %s", base.name)
            except StoppedByKazma as exc:
                logger.info("[backup] %s; the next sweep takes it", exc)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                logger.warning("[backup] base backup failed: %s", exc)
                alert("backup.pg_base_backup", "The weekly database base backup failed", str(exc)[:500],
                      severity="warn", cooldown_s=6 * 3600.0)
    removed = prune(archive_dir, root)
    pushed = _push_offsite(archive_dir, root=root, tag=str(record.get("offsite_tag") or ""))
    logger.info("[backup] WAL archive: %s; %d segment(s) pruned; offsite %s",
                problem or "current", removed, json.dumps(pushed))
    return problem or "current"


# -- restore ------------------------------------------------------------------------------------------


def _base_before(target_time: str, bases: list[Path]) -> Path:
    """The newest base backup taken before *target_time* (a time without a
    zone is this machine's, as the service reads ``recovery_target_time``).
    A base taken after it cannot replay back to it: Postgres refuses a
    recovery target before the backup's own end."""
    from datetime import datetime

    try:
        when = datetime.fromisoformat(target_time.strip()).astimezone().timestamp()
    except ValueError as exc:
        raise ValueError(f"{target_time!r} is not a time: write it like 2026-11-20 14:05") from exc
    earlier = [b for b in bases if int(b.name) < when]
    if not earlier:
        if not bases:
            raise ValueError("there is no base backup to restore from")
        oldest = time.strftime("%Y-%m-%d %H:%M", time.localtime(min(int(b.name) for b in bases)))
        raise ValueError(f"the oldest base backup is from {oldest}: a restore can go back to then, not before")
    return max(earlier, key=lambda b: int(b.name))


def generation_for(target_time: str, record: dict[str, Any]) -> dict[str, Any]:
    """The server whose archive covers *target_time*: the record's own, or,
    for a time before it was set up, the one it replaced (``previous``,
    ``postgres_upgrade``), whose archive and base backups were kept."""
    from datetime import datetime

    previous = record.get("previous") or {}
    if not previous:
        return record
    try:
        when = datetime.fromisoformat(target_time.strip()).astimezone().timestamp()
    except ValueError as exc:
        raise ValueError(f"{target_time!r} is not a time: write it like 2026-11-20 14:05") from exc
    return previous if when < float(record.get("installed_at") or 0) else record


def _conf_string(value: str) -> str:
    """*value* as a quoted string of a Postgres configuration file.

    The file's reader takes a backslash as an escape (``\\P`` reads as ``P``)
    and a doubled quote as one quote. Written as it is, a Windows path lost
    every separator: on the owner's install (2026-11-14) the restore command
    read ``copy "C:ProgramDataKazmapg_wal_archive-18%f"``, found no segment,
    and no point-in-time restore on Windows could replay past its base
    backup. ``ALTER SYSTEM`` quotes this way too; the restore writes the file
    itself (the server is not running)."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def restore_to(target_time: str, new_data_dir: Path, archive_dir: Path, *, base: Path | None = None,
               os_name: str = "windows", base_root: Path | None = None) -> list[str]:
    """Lay the newest base backup older than *target_time* into *new_data_dir*
    and set it to replay the archived WAL up to that time. Returns the steps
    left to the operator (start it on a spare port, check, switch). The live
    data folder is never touched. *base_root*: the base backups of the server
    whose archive *archive_dir* is (:func:`generation_for`)."""
    if new_data_dir.exists() and any(new_data_dir.iterdir()):
        raise ValueError(f"{new_data_dir} is not empty: a restore goes into a new folder")
    base = base or _base_before(target_time, _base_backups(base_root))
    new_data_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(base / "base.tar.gz", "r:gz") as tar:
        tar.extractall(new_data_dir, filter="data")
    copy = (f'copy "{archive_dir}\\%f" "%p"' if os_name == "windows"
            else f'cp "{Path(archive_dir).as_posix()}/%f" "%p"')
    with (new_data_dir / "postgresql.auto.conf").open("a", encoding="utf-8") as fh:
        fh.write(f"\nrestore_command = {_conf_string(copy)}\n"
                 f"recovery_target_time = {_conf_string(target_time)}\n"
                 "recovery_target_action = 'promote'\n"
                 "archive_mode = 'off'\n")
    (new_data_dir / "recovery.signal").write_text("", encoding="utf-8")
    return [
        f"Start it on a spare port: pg_ctl -D \"{new_data_dir}\" -o \"-p 55432\" start",
        "Check it: psql -p 55432 -U postgres -d kazma (the rows you expect are there)",
        "Then stop Kazma, stop the service, point the service's data folder at it (or copy it over), start.",
    ]
