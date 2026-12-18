"""Universal backup — back up EVERYTHING in kazma-data.

The one-shot backup that "never leaves anything behind": every SQLite DB
(WAL-safe via the Online Backup API) and every asset/file/dir. Postgres
shared-state dumps are **not** inlined here — they run as the separate
``native_pg_backup`` handler (same 24h loop / Backup UI). The manifest
records PG as handled-by-native_pg_backup. Triggered by the 24h auto
loop (``native_backup``) and manually from the Backup UI / API.
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any
from kazma_core.atomic_files import atomic_write_text

logger = logging.getLogger(__name__)

__all__ = ["perform_universal_backup", "list_universal_backups", "latest_universal_backup", "selectable_databases"]

# Directories/patterns to EXCLUDE from the backup (never copy these).
_EXCLUDE_DIRS = frozenset({"backups", "__pycache__", ".git", "node_modules", ".tmp", "cache", "lo-profile"})
_EXCLUDE_SUFFIXES = (".pyc", "-wal", "-shm", "-journal", ".tmp")
_DEFAULT_RETENTION = 7

# Root files that must be in every backup regardless of how an operator
# has configured backups.extra_paths. Setting extra_paths REPLACES the
# default list, so anyone who set it to name their own folder silently
# dropped these -- a config change should not be able to quietly remove
# the file that makes a restore usable.
_ALWAYS_ROOT: tuple[str, ...] = ("kazma.yaml",)

# Live progress for the UI (phase + detail). Updated by perform_universal_backup,
# read by GET /api/backup/status.
_backup_progress: dict[str, Any] = {"phase": "idle", "detail": "", "error": ""}
# Serializes the concurrent-backup guard (check + phase flip must be atomic
# across the 24h loop thread and a manual UI trigger).
_backup_lock = threading.Lock()
# A run stuck in a mid phase longer than this is treated as crashed (process
# kill / hung thread) so the cadence and the manual button can never be bricked
# by a stale progress flag. Shared by the in-process lock and the API gate.
_STALE_AFTER_SECONDS = 1800


def backup_progress_is_stale(progress: dict[str, Any] | None = None) -> bool:
    """True when progress shows a mid phase older than _STALE_AFTER_SECONDS.

    Used by both ``perform_universal_backup``'s lock and the ``/api/backup/now``
    gate so they agree a hung run is treated as crashed instead of blocking
    every future backup forever (incident 2026-08-16: the manual button kept
    returning "A backup is already running" long after the run had died).
    """
    p = progress if progress is not None else _backup_progress
    phase = p.get("phase")
    started_ts = p.get("started_ts")
    return (
        phase not in ("idle", "done", "error")
        and isinstance(started_ts, (int, float))
        and time.time() - started_ts > _STALE_AFTER_SECONDS
    )


def get_backup_progress() -> dict[str, Any]:
    """Return the current backup progress state (for the UI status poll)."""
    return dict(_backup_progress)


def _set_progress(phase: str, **kwargs: Any) -> None:
    # Swap in a fresh dict (rebinding is atomic) — clear()+update() let a
    # concurrent GET /api/backup/status observe a half-cleared dict.
    global _backup_progress
    _backup_progress = {"phase": phase, **kwargs}


def _data_dir() -> Path:
    from kazma_core.paths import data_dir

    return Path(data_dir())


def _universal_dir() -> Path:
    return _data_dir() / "backups" / "universal"


# ── Backup-audit gaps (2026-08-15): .env, root work artifacts, offsite ──────
# The universal sweep only scanned kazma-data/, which left three things
# unprotected: the install-root .env (KAZMA_SECRET / vault key / DSN — with
# it lost, the backed-up encrypted vault is unrecoverable), agent-generated
# deliverables at the workspace root (research/ etc.), and any offsite copy
# (a single disk failure took data + all backup generations at once).


def _offsite_config() -> dict[str, Any]:
    """Live-read offsite sync config (mirrors pg_backup's reader; never raises).

    Keys: ``backups.offsite.provider`` (google_drive|onedrive|webdav|s3),
    ``backups.offsite.enabled``, legacy ``backups.offsite.rclone_remote``
    (kept for backward compatibility — if only rclone_remote is set, rclone
    is used as before), and ``backups.offsite.keep`` (how many offsite copies
    to keep, :func:`offsite_keep`).

    ``enabled`` is the one answer to "does the universal backup's copy leave
    the machine": the switch on (unset: on) AND somewhere to go, a native
    provider or an rclone remote. The switch alone is not a copy:
    ``kazma.yaml`` ships it on with neither, and a reader of the switch alone
    said a fresh install sent a copy away (2026-12-02). No reader of this
    config can get the switch-alone answer.

    Settings that cannot be read send nothing, said: ``unreadable`` is True,
    a WARNING names it, and the backup's skip says so (it said "no offsite
    provider configured" after a DEBUG line).
    """
    cfg: dict[str, Any] = {
        "enabled": False, "provider": "", "rclone_remote": "", "keep": DEFAULT_OFFSITE_KEEP,
        "unreadable": False,
    }
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        cfg["provider"], cfg["rclone_remote"], cfg["enabled"] = _universal_copy_settings(store)
        cfg["keep"] = offsite_keep(store.get(OFFSITE_KEEP_KEY))
    except Exception as exc:
        cfg.update(enabled=False, unreadable=True)
        logger.warning("[universal-backup] the offsite settings could not be read (%s): no offsite copy "
                       "is sent this time", type(exc).__name__)
    return cfg


def _universal_copy_settings(store: Any) -> tuple[str, str, bool]:
    """``(provider, rclone remote, whether the universal backup's copy
    goes)`` as *store* holds them. The one rule (AGENTS.md section 35): the
    switch on (unset: on) AND a native provider or an rclone remote -- the
    switch alone is not a copy. Read by :func:`_offsite_config` and
    :func:`plain_copy_configured`. Raises what the store raises."""
    provider = str(store.get("backups.offsite.provider") or "").strip()
    remote = str(store.get("backups.offsite.rclone_remote") or "").strip()
    enabled = store.get("backups.offsite.enabled")
    switched_on = bool(enabled) if enabled is not None else True
    return provider, remote, switched_on and bool(provider or remote)


#: The setting that says how many offsite copies Kazma keeps.
OFFSITE_KEEP_KEY = "backups.offsite.keep"

#: Offsite copies kept when ``backups.offsite.keep`` is not set: as many as
#: the local copies (``backups.retention``, 7). At the 6-hour cadence that is
#: the last day and three quarters; a longer history is a larger number, or
#: restic's own retention.
DEFAULT_OFFSITE_KEEP = 7


def offsite_keep(value: Any) -> int:
    """``backups.offsite.keep`` as a count: 0 keeps every copy.

    A value that is not a whole number is the default, never "keep all" and
    never "keep none": a typo must not start deleting, nor stop it.
    """
    if value is None or isinstance(value, bool):
        return DEFAULT_OFFSITE_KEEP
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_OFFSITE_KEEP
    return max(0, number)


#: The offsite copies Kazma made, named by the second its backup started: a
#: zip from a native provider, a folder from rclone (``lsf`` ends it in "/").
#: Nothing else in the folder is ever deleted.
_NATIVE_COPY = re.compile(r"^(\d+)\.zip$")
_RCLONE_COPY = re.compile(r"^(\d+)/$")
#: Deleting old copies stops after this long; what is left goes next run.
_PRUNE_BUDGET_S = 120.0

def _prune_errors() -> tuple[type[BaseException], ...]:
    """What a prune step can raise and still leave the backup whole: a
    provider's own errors (``cloud_sync.PROVIDER_ERRORS``) and, on the rclone
    path, a process that could not be run. Anything else is a bug and raises.
    """
    import subprocess
    from kazma_core.backup.cloud_sync import PROVIDER_ERRORS

    return (*PROVIDER_ERRORS, subprocess.SubprocessError)

#: One rclone listing or folder delete.
_RCLONE_PRUNE_CALL_S = 60


def _old_copies(names: list[str], pattern: re.Pattern[str], current: str, keep: int) -> list[str]:
    """The copies past the newest ``keep``, oldest first; ``current`` is kept.

    ``current`` is the copy this run just made. A listing without it is not
    trusted (a stale or cut answer may be missing others too):
    :class:`ValueError`, and nothing is deleted.
    """
    if current not in names:
        raise ValueError(f"the listing does not show the copy just made ({current})")
    older: list[tuple[int, str]] = []
    for name in names:
        match = pattern.match(name)
        if match and name != current:
            older.append((int(match.group(1)), name))
    older.sort(reverse=True)
    return [name for _, name in reversed(older[max(0, keep - 1):])]


async def _prune_offsite(
    list_names: Any, delete_one: Any, *, pattern: re.Pattern[str], current: str, keep: int,
) -> dict[str, Any]:
    """Delete the offsite copies past the newest ``keep`` (2026-11-03).

    Kazma kept every copy, 4 a day at ~650 MB, until the owner deleted them by
    hand. Runs only after the copy was made, on the path that made it; never
    fails the backup. The answer joins the offsite result: ``pruned`` (names
    deleted), ``prune_error`` (why one or all could not be), ``prune_left``
    (copies the time budget left for the next run).
    """
    if keep <= 0:
        return {}
    try:
        return await _prune_offsite_steps(list_names, delete_one, pattern, current, keep)
    except _prune_errors() as exc:  # a prune must never fail the backup
        logger.warning("[universal-backup] offsite prune failed: %s", exc)
        return {"prune_error": f"offsite prune failed: {str(exc)[:200]}"}


async def _prune_offsite_steps(
    list_names: Any, delete_one: Any, pattern: re.Pattern[str], current: str, keep: int,
) -> dict[str, Any]:
    try:
        listing = await list_names()
    except _prune_errors() as exc:  # reported in the answer
        listing = {"ok": False, "error": str(exc)}
    if not isinstance(listing, dict):
        listing = {"ok": False, "error": "not an answer"}
    if not listing.get("ok"):
        err = f"could not list the offsite copies: {str(listing.get('error') or 'no answer')[:200]}"
        logger.warning("[universal-backup] %s; none deleted", err)
        return {"prune_error": err}
    try:
        old = _old_copies([str(n) for n in listing.get("names") or []], pattern, current, keep)
    except ValueError as exc:
        logger.warning("[universal-backup] %s; no old offsite copy deleted", exc)
        return {"prune_error": str(exc)}
    pruned: list[str] = []
    failed: list[str] = []
    deadline = time.monotonic() + _PRUNE_BUDGET_S
    for name in old:
        if time.monotonic() >= deadline:
            break
        try:
            answer = await delete_one(name)
        except _prune_errors() as exc:  # reported in the answer
            answer = {"ok": False, "error": str(exc)}
        if isinstance(answer, dict) and answer.get("ok"):
            pruned.append(name)
        else:
            why = answer.get("error") if isinstance(answer, dict) else None
            failed.append(f"{name}: {str(why or 'refused')[:120]}")
    out: dict[str, Any] = {"pruned": pruned}
    if pruned:
        logger.info(
            "[universal-backup] deleted %d old offsite copies, keeping the newest %d: %s",
            len(pruned), keep, ", ".join(pruned),
        )
    if failed:
        out["prune_error"] = "; ".join(failed)[:300]
        logger.warning("[universal-backup] could not delete old offsite copies: %s", out["prune_error"])
    left = len(old) - len(pruned) - len(failed)
    if left:
        out["prune_left"] = left
        logger.info("[universal-backup] %d old offsite copies left for the next run", left)
    return out


async def _cannot_list() -> dict[str, Any]:
    return {"ok": False, "error": "this provider cannot list its copies"}


async def _cannot_delete(name: str) -> dict[str, Any]:
    return {"ok": False, "error": "this provider cannot delete a copy"}


def _rclone_exe() -> str | None:
    """rclone by the one finder (``host_programs``): the path every call runs.
    Checking it and then running a bare "rclone" failed under a short PATH
    (launchd) with "[Errno 2]" instead of "skipped" (the review of 5ed20a3bc)."""
    from kazma_core.host_programs import find

    return find("rclone")


async def _rclone_list_copies(base_remote: str) -> dict[str, Any]:
    """The folders in the rclone remote, as ``lsf --dirs-only`` names them."""
    import asyncio
    import subprocess

    rclone = await asyncio.to_thread(_rclone_exe)
    if rclone is None:
        return {"ok": False, "error": "rclone is not installed"}
    try:
        proc = await asyncio.to_thread(
            subprocess.run,
            [rclone, "lsf", "--dirs-only", "--", base_remote],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_RCLONE_PRUNE_CALL_S,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"rclone lsf timed out after {_RCLONE_PRUNE_CALL_S}s"}
    if proc.returncode != 0:
        return {"ok": False, "error": f"rclone lsf: {(proc.stderr or '').strip()[:200]}"}
    return {"ok": True, "names": [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]}


async def _rclone_delete_copy(base_remote: str, name: str) -> dict[str, Any]:
    """Remove one copy folder, for good (Drive's trash would keep its space)."""
    import asyncio
    import subprocess

    match = _RCLONE_COPY.match(name)
    if not match:
        return {"ok": False, "error": f"not a Kazma backup copy: {name!r}"}
    target = f"{base_remote.rstrip('/')}/{match.group(1)}"
    rclone = await asyncio.to_thread(_rclone_exe)
    if rclone is None:
        return {"ok": False, "error": "rclone is not installed"}
    try:
        proc = await asyncio.to_thread(
            subprocess.run,
            [rclone, "purge", "--drive-use-trash=false", "--", target],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_RCLONE_PRUNE_CALL_S,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"rclone purge timed out after {_RCLONE_PRUNE_CALL_S}s"}
    if proc.returncode == 0:
        return {"ok": True}
    err = (proc.stderr or "").strip()
    if "directory not found" in err.lower():
        return {"ok": True, "already_gone": True}
    return {"ok": False, "error": f"rclone purge: {err[:200]}"}


def _pg_dump_stale_hours() -> float:
    """Stale threshold = backup cadence + slack (audit M-14).

    Derived live from ``worker_bootstrap._BACKUP_EXPORT_INTERVAL_HOURS`` so a
    6h loop cannot keep reporting PG "ok" for a day-old dump.
    """
    try:
        from kazma_core.memory.worker_bootstrap import _BACKUP_EXPORT_INTERVAL_HOURS

        return float(_BACKUP_EXPORT_INTERVAL_HOURS) + 2.0
    except Exception:
        return 8.0


#: Kept as a name the tests/docs already grep. Value is derived; do not
#: hard-code 26h again.
_PG_DUMP_STALE_HOURS = _pg_dump_stale_hours()


def _pg_dump_state() -> dict[str, Any]:
    """What the Postgres dump ACTUALLY looks like right now.

    This used to be the literal ``{"ok": True, "note": "handled by
    native_pg_backup task"}``. It was written when the redundant second
    ``pg_dump`` was removed from this function, and it is true only in the
    sense that some other task is responsible -- it says nothing about
    whether that task has ever run, or when.

    So every manifest reported the main database as healthy, including the
    ones written while the newest dump was a day old. A backup manifest that
    cannot report a missing Postgres dump is exactly the class of mechanism
    this file's own history is full of: it speaks only when it succeeds.
    """
    state: dict[str, Any] = {"ok": False, "note": "handled by native_pg_backup task"}
    try:
        from kazma_core.db.pg_backup import pg_backup_enabled

        if not pg_backup_enabled():
            # SQLite installs have no Postgres to dump; that is not a failure.
            return {"ok": True, "skipped": "postgres backend not in use"}
    except Exception:  # noqa: BLE001
        logger.debug("[universal-backup] pg_backup_enabled check failed", exc_info=True)

    try:
        pg_dir = _data_dir() / "backups" / "pg"
        dumps = sorted(
            (f for f in pg_dir.glob("pg_shared_*.dump") if f.is_file()),
            key=lambda f: f.stat().st_mtime,
        )
        if not dumps:
            state["error"] = "no Postgres dump exists yet"
            return state

        newest = dumps[-1]
        stat = newest.stat()
        age_h = max(0.0, (time.time() - stat.st_mtime) / 3600.0)
        stale_h = _pg_dump_stale_hours()
        state.update({
            "ok": age_h <= stale_h,
            "dump": newest.name,
            "size": stat.st_size,
            "age_hours": round(age_h, 2),
            "generations": len(dumps),
        })
        if not state["ok"]:
            state["error"] = (
                f"newest Postgres dump is {age_h:.1f}h old (stale past "
                f"{stale_h:.0f}h) -- the main database is not "
                "being dumped on schedule"
            )
    except Exception as exc:  # noqa: BLE001
        state["error"] = f"could not inspect the Postgres dumps: {str(exc)[:200]}"
    return state


def _copy_root_artifacts(dest: Path) -> dict[str, Any]:
    """Copy the install-root .env + configured root work artifacts into *dest*.

    ``backups.extra_paths`` (ConfigStore, comma-separated, default
    ``research``) names workspace-root dirs/files to include — agent
    deliverables that live outside kazma-data/ and outside git. The .env is
    copied verbatim: it is the recovery key for the encrypted vault inside
    settings.db, so an encrypted copy keyed BY it would be circular. The copy
    is readable by this account only (``file_access.copy_private``): with
    ``shutil.copy2`` it took what the backups folder grants, and sat beside
    ``dbs/vault.db`` readable by Users (2026-11-15). The offsite copy leaves
    it out (:func:`_offsite_leaves_out`).
    """
    from kazma_core.security.file_access import copy_private

    result: dict[str, Any] = {"env": None, "artifacts": []}
    root = _data_dir().parent
    try:
        env_path = root / ".env"
        if env_path.is_file():
            target = dest / ".env"
            restricted = copy_private(env_path, target)
            result["env"] = {"path": ".env", "size": target.stat().st_size, "restricted": restricted}
        else:
            result["env"] = {"path": ".env", "missing": True}
    except Exception:
        logger.warning("[universal-backup] .env copy failed", exc_info=True)
        result["env"] = {"path": ".env", "error": True}

    # kazma.yaml is the MCP server registry, connector wiring and model
    # routing -- the difference between a restored install that runs and one
    # that boots with no tools and no connectors. It sits at the install root
    # rather than in kazma-data, so the sweep never saw it. Configured
    # extra_paths REPLACE this default, so _ALWAYS_ROOT below re-adds it.
    extra: list[str] = ["research", *_ALWAYS_ROOT]
    try:
        from kazma_core.config_store import get_config_store

        raw = get_config_store().get("backups.extra_paths")
        if isinstance(raw, str) and raw.strip():
            extra = [p.strip() for p in raw.split(",") if p.strip()]
        elif isinstance(raw, (list, tuple)) and raw:
            extra = [str(p).strip() for p in raw if str(p).strip()]
        for must in _ALWAYS_ROOT:
            if must not in extra:
                extra.append(must)
    except Exception:
        logger.debug("[universal-backup] extra_paths read failed", exc_info=True)

    for name in extra:
        try:
            src = root / name
            if not src.exists():
                continue
            target = dest / name
            if src.is_dir():
                failures: list[dict[str, str]] = []
                links: list[Path] = []
                count = _robust_copytree(src, target, failures, links=links)
                row: dict[str, Any] = {"path": name, "files": count, **_links_row(links, src.parent, src)}
                if failures:
                    row["failed"] = len(failures)
                    row["failures"] = failures[:_FAILURES_LISTED]
                result["artifacts"].append(row)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                result["artifacts"].append({"path": name, "size": target.stat().st_size})
        except Exception:
            logger.warning("[universal-backup] root artifact %r failed", name, exc_info=True)
            result["artifacts"].append({"path": name, "error": True})
    return result


def _offsite_leaves_out(rel_path: str) -> bool:
    """Is this file of a backup left out of the offsite copies?

    Files of a backup the offsite copies never carry (2026-11, FA-215, the
    owner's decision): the install's ``.env`` holds the vault key, and the
    offsite zip and the rclone copy are plain. The local backup keeps it (it
    is the vault's recovery key), and so does the restic snapshot, which is
    encrypted; the vault key is escrowed apart from both.

    By the registry's own secret-file NAME rule
    (``store_registry.is_secret_file_name``), at any depth (audit 2026-11-10):
    only the root ``.env`` was left out, so a ``meta.env`` in a migration's
    leftover folder, or an ``.env`` in a copied asset folder, went offsite.
    """
    from kazma_core.store_registry import is_secret_file_name

    return is_secret_file_name(PurePosixPath(rel_path).name)


def _offsite_files(dest: Path) -> list[Path]:
    """Every file of the backup the offsite copies carry."""
    return [f for f in dest.rglob("*")
            if f.is_file() and not _offsite_leaves_out(f.relative_to(dest).as_posix())]


def _rclone_glob_escape(text: str) -> str:
    """*text* as an rclone filter glob matching only itself."""
    return "".join(f"\\{ch}" if ch in "\\*?[]{}" else ch for ch in text)


def _offsite_rclone_excludes(dest: Path) -> list[str]:
    """``--exclude`` arguments for every file the offsite copies leave out.

    Each file by its own anchored path, found with the zip's rule, so the two
    offsite paths leave out exactly the same files.
    """
    args: list[str] = []
    for f in sorted(dest.rglob("*")):
        rel = f.relative_to(dest).as_posix()
        if f.is_file() and _offsite_leaves_out(rel):
            args += ["--exclude", "/" + _rclone_glob_escape(rel)]
    return args


def _create_private_archive(path: Path) -> None:
    """Make *path* an empty file readable by this account only, for an
    archive to be written into; ``OSError`` (and nothing left) when the
    restriction does not hold. A backup's archive holds the vault, and a
    downloaded one its ``.env`` too: it was written with what the backups
    folder grants (readable by Users, 2026-11-15)."""
    from kazma_core.security.file_access import create_private

    if not create_private(path):
        path.unlink(missing_ok=True)
        raise OSError(f"{path.name} could not be made readable by this account only; not written")


def _zip_backup_dir(dest: Path) -> Path:
    """Compress the finished backup directory into a single .zip archive.

    One file instead of a folder tree: the cloud copy becomes atomic (a
    partial upload can't masquerade as a complete backup), uploads are a
    handful of API calls instead of hundreds, and SQLite DBs compress 5-10x.
    The archive is the offsite copy: what :func:`_offsite_leaves_out` names
    is left out.
    """
    import zipfile

    files = _offsite_files(dest)
    if not files:
        raise RuntimeError("backup directory is empty — nothing to archive")
    zip_path = dest.parent / f"{dest.name}.zip"
    tmp_path = dest.parent / f".{dest.name}.zip.tmp"
    tmp_path.unlink(missing_ok=True)
    try:
        # It holds the (encrypted) vault: readable by this account only from
        # its first byte, like every archive of a backup.
        _create_private_archive(tmp_path)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for f in files:
                zf.write(f, f.relative_to(dest).as_posix())
        tmp_path.replace(zip_path)
        return zip_path
    finally:
        # Never leave a half-written archive behind (e.g. crash mid-zip).
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def plain_copy_configured() -> bool:
    """True when a plain copy of the install's data is set to leave the
    machine (restic's copies are encrypted and are not this):

    * the universal backup's copy, while the offsite copy is on and has
      somewhere to go: a native provider's zip or rclone's folder
      (:func:`_offsite_sync` sends nothing with neither set);
    * the Postgres WAL archive's: every segment and weekly base backup goes
      to the native provider (``wal_archive._push_offsite``) whatever
      ``backups.offsite.enabled`` says, so a provider set is a plain copy --
      unless the encrypted cloud copy is switched on
      (``encrypted_cloud.covers_wal``, the rule the push itself asks): then
      the archive goes encrypted, or stays here, never plain.

    The switch alone is not a copy: ``kazma.yaml`` ships it on with no
    provider and no remote, and the rule that read the switch alone said
    every fresh install sent a plain copy away, refusing the switch-on and
    telling the cloud profile a backup left the machine (2026-12-02).

    The one answer to "is a plain copy configured": asked by the Spaces
    switch-on check (S1-33, decision N10) and the backup page. False only
    when nothing plain leaves (``tests/test_encrypted_cloud_plain_answer.py``
    runs every plain sender under every setting). Every path that sends a
    plain copy also asks :func:`_plain_copy_refused` before anything leaves.
    Raises when the settings cannot be read: unknown is never "no"."""
    from kazma_core.backup.encrypted_cloud import covers_wal
    from kazma_core.config_store import get_config_store

    provider, _remote, universal_copy = _universal_copy_settings(get_config_store())
    return universal_copy or (bool(provider) and not covers_wal())


def _plain_copy_refused() -> str:
    """Why a plain copy of the backup may not leave the machine, or "".

    Decision N10 (Spaces S1-28): once the install enforces Spaces and holds
    a second account, the backup holds other people's spaces, and every copy
    that leaves the machine is encrypted -- restic's. The plain copies (a
    native provider's zip, rclone's folder) are refused; an identity store
    that cannot be read refuses too. One account: nothing changes."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return ""
    from kazma_core.spaces.identity import IdentityUnavailable, accounts_besides_owner

    try:
        several = bool(accounts_besides_owner())
    except IdentityUnavailable:
        return ("The accounts could not be read, so no unencrypted copy of the backup left the machine; "
                "the encrypted copies are not affected.")
    if not several:
        return ""
    return ("This install holds several people's spaces, so an unencrypted copy of its backup does not "
            "leave the machine. Settings -> Backup: switch on the Encrypted cloud copy, then under "
            "Offsite Backup (Cloud Sync) turn off \"Send an unencrypted copy (a zip) after each backup\".")


def _offsite_sync(dest: Path) -> dict[str, Any]:
    """Upload the finished backup to the configured cloud provider (fail-open).

    The ONLY protection against disk death. The backup directory is zipped
    into ONE archive (manifest included) and uploaded as a single file via the
    native cloud_sync providers (Google Drive / OneDrive / WebDAV / S3).
    Falls back to the legacy rclone folder copy if only ``rclone_remote`` is
    set. Never raises — any error logs and skips.
    """
    import asyncio

    cfg = _offsite_config()
    if cfg.get("unreadable"):
        return {"skipped": "the offsite settings could not be read"}
    if not cfg["enabled"]:
        nowhere = not (cfg["provider"] or cfg["rclone_remote"])
        return {"skipped": "no offsite provider configured" if nowhere else "offsite sync disabled"}
    refused = _plain_copy_refused()
    if refused:
        logger.warning("[universal-backup] %s", refused)
        return {"ok": False, "error": refused, "refused": "plain_copy"}
    _set_progress("offsite", detail="Zipping + uploading to cloud…")

    async def _rclone(reason: str = "") -> dict[str, Any]:
        """Copy the backup out with rclone. The independent second path.

        rclone carries its OWN OAuth credential, which is the entire point:
        the native google_drive provider borrows the Gmail refresh token, so
        one revoked grant takes out mail AND every offsite backup at once.
        A fallback that shares the failing credential is not a fallback.
        """
        if not cfg["rclone_remote"]:
            return {"skipped": "no offsite provider configured"} if not reason else {
                "ok": False, "error": reason,
                "note": "no rclone remote configured to fall back to",
            }
        rclone = await asyncio.to_thread(_rclone_exe)
        if rclone is None:
            return {"skipped": "rclone not found on PATH (configure a native provider instead)"} if not reason else {
                "ok": False, "error": reason, "note": "rclone not on PATH",
            }
        import subprocess

        from kazma_core.backup import rclone_policy

        try:
            base_remote = rclone_policy.validate_remote(cfg["rclone_remote"])
        except rclone_policy.RemoteRefused as exc:
            from kazma_core.errors import refusal_message

            return {"ok": False, "error": refusal_message(exc), "via": "rclone"}
        remote = f"{base_remote.rstrip('/')}/{dest.name}"
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [rclone, "copy", "--transfers", "4",
                 *_offsite_rclone_excludes(dest),
                 "--", str(dest), remote],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=1800,
            )
        except subprocess.TimeoutExpired:
            # A timed-out copy is a failed copy, answered once (audit
            # 2026-10-26 AUD-045): it used to escape into the native path's
            # handler, which ran rclone a second time -- another 30 minutes.
            err = "rclone copy timed out after 1800s"
            logger.warning("[universal-backup] %s", err)
            return {"ok": False, "remote": remote, "via": "rclone",
                    "error": f"{reason} | rclone: {err}" if reason else err}
        if proc.returncode == 0:
            logger.info("[universal-backup] offsite sync complete via rclone: %s", remote)
            out: dict[str, Any] = {"ok": True, "remote": remote, "via": "rclone"}
            if reason:
                out["fallback_used"] = True
                out["primary_error"] = reason[:300]
            out.update(await _prune_offsite(
                lambda: _rclone_list_copies(base_remote),
                lambda name: _rclone_delete_copy(base_remote, name),
                pattern=_RCLONE_COPY, current=f"{dest.name}/", keep=offsite_keep(cfg.get("keep")),
            ))
            return out
        err = (proc.stderr or "")[:300]
        logger.warning("[universal-backup] rclone offsite sync failed: %s", err)
        return {"ok": False, "remote": remote, "via": "rclone",
                "error": f"{reason} | rclone: {err}" if reason else err}

    async def _run() -> dict[str, Any]:
        # Native providers take priority
        if cfg["provider"]:
            try:
                from kazma_core.backup.cloud_sync import get_sync_provider

                # Settings and vault reads, then a zip of the backup (audit 2026-10-26 AUD-111).
                provider = await asyncio.to_thread(get_sync_provider)
                if provider is None:
                    return {"skipped": f"unknown provider: {cfg['provider']}"}
                try:
                    zip_path = await asyncio.to_thread(_zip_backup_dir, dest)
                except Exception as exc:
                    logger.warning("[universal-backup] zipping backup failed: %s", exc)
                    return {"ok": False, "error": f"zip failed: {exc}"}
                try:
                    result = await provider.upload_file(zip_path, zip_path.name)
                finally:
                    # The archive is a transient upload artifact — the local
                    # backup dir stays authoritative.
                    try:
                        zip_path.unlink()
                    except OSError:
                        pass
                if result.get("ok"):
                    logger.info(
                        "[universal-backup] offsite sync complete: %s",
                        result.get("remote"),
                    )
                    result.setdefault("via", cfg["provider"])
                    result.update(await _prune_offsite(
                        getattr(provider, "list_backups", _cannot_list),
                        getattr(provider, "delete_backup", _cannot_delete),
                        pattern=_NATIVE_COPY, current=zip_path.name, keep=offsite_keep(cfg.get("keep")),
                    ))
                    return result
                logger.warning(
                    "[universal-backup] offsite sync failed: %s — trying rclone",
                    result.get("error"),
                )
                primary_error = str(result.get("error") or "native provider failed")
            except Exception as exc:
                logger.warning(
                    "[universal-backup] native offsite sync error: %s — trying rclone", exc
                )
                primary_error = str(exc)
            # The fallback runs once, outside the native path's handler
            # (audit 2026-10-26 AUD-045): inside it, a fallback that raised
            # was caught there and rclone ran again.
            return await _rclone(primary_error)

        return await _rclone()

    # The upload or copy (1800 s), then the prune: one listing, and deletes
    # for at most _PRUNE_BUDGET_S plus the one in flight. On a loop of its
    # own wherever it is called. Until 2026-12-05, called on a loop's own
    # thread it scheduled _run() on that very loop and blocked the loop
    # waiting for it: nothing ran until its 2100 s timeout.
    from kazma_core.eventloop import run_coroutine_sync

    try:
        return run_coroutine_sync(_run(), name="kazma-offsite-sync")
    except Exception as exc:
        logger.warning("[universal-backup] offsite sync error: %s", exc)
        return {"ok": False, "error": str(exc)}


def _should_exclude(name: str, is_dir: bool = False) -> bool:
    if name in _EXCLUDE_DIRS:
        return True
    return any(name.endswith(suf) for suf in _EXCLUDE_SUFFIXES)


def _rmtree_force(path: Path) -> None:
    """Force-remove a directory tree on Windows (handles read-only + locked files).

    shutil.rmtree on Windows fails with WinError 145 ("directory is not empty")
    when files have read-only attributes or handles are briefly open. This
    clears the read-only bit on each file before removal. What cannot be
    removed does not stop the rest; ``OSError`` when the folder is still there
    at the end (a link, which ``rmtree`` refuses, was answered as deleted).
    """
    import stat

    def _on_error(func: Any, fpath: str, exc_info: Any) -> None:
        if func not in (os.unlink, os.rmdir):
            return  # a check or a listing, not a delete: the end says it
        try:
            os.chmod(fpath, stat.S_IWRITE)
            func(fpath)
        except Exception:
            # Last resort: try once more after a tiny sleep (handle release).
            import time
            time.sleep(0.1)
            try:
                os.chmod(fpath, stat.S_IWRITE)
                func(fpath)
            except Exception:
                pass  # leave it; not worth crashing the delete

    shutil.rmtree(path, onerror=_on_error)
    if os.path.lexists(path):
        raise OSError(errno.ENOTEMPTY, "the folder could not be removed whole", str(path))


#: How long to wait for a writer to release the database before giving up.
#: The default is 5s, which is nothing against a store being written
#: continuously.
_DB_BUSY_TIMEOUT_S = 60.0


def selectable_databases(data_root: Path) -> list[Path]:
    """The databases a universal backup will copy, under *data_root*.

    Exported so the restore drill can ask the SAME question rather than
    re-deriving it. Its first version compared the backup against every
    ``*.db`` on disk and flagged hundreds of content-addressed cache files as
    "missing" — a completeness check is only meaningful against the set the
    backup actually intends to take.
    """
    from kazma_core.store_registry import NOT_BACKED_UP, kept_out_of_backups

    def _in_kept_out_folder(f: Path) -> bool:
        # A database inside a data-dir folder the registry keeps out of
        # backups: a migration's staging folder holds the bundle's vault.db.
        parts = f.relative_to(data_root).parts
        return len(parts) > 1 and kept_out_of_backups(parts[0])

    from kazma_core.backup.data_files import linked_files_at_top
    from kazma_core.workspace.real_paths import own_files

    if not data_root.is_dir():
        return []
    # A database that is a link directly in the data folder is the install's
    # own layout: without it, it was in no backup and the drill judged by the
    # same list. One whose disk is away is listed, and fails to copy.
    return [
        f
        for f in sorted([*own_files(data_root, unreadable=[], linked_at_top=True), *linked_files_at_top(data_root)])
        if f.match("*.db")
        and not any(p in _EXCLUDE_DIRS for p in f.parts)
        # A store the registry keeps out of backups, and says why: the Time
        # Travel steps (snapshots.db, TT-05).
        and not (f.parent == data_root and f.name in NOT_BACKED_UP)
        and not _in_kept_out_folder(f)
    ]


def _table_count(db: Path) -> int | None:
    """Tables in *db*, or None if it cannot be read.

    None is deliberately distinct from 0: "I could not tell" must not be
    recorded as "there was nothing there", or a future drill would excuse a
    real loss on the strength of a failed read.
    """
    try:
        from kazma_core.db.sqlite_session import connect_read_only
        conn = connect_read_only(db)  # the live source, at the moment of its copy
        try:
            return int(
                conn.execute(
                    "SELECT count(*) FROM sqlite_master WHERE type='table'"
                ).fetchone()[0]
            )
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        logger.debug("[universal-backup] table count failed for %s", db, exc_info=True)
        return None


def _backup_one_db(src: Path, dest: Path) -> bool:
    """WAL-safe copy of a single SQLite database via the Online Backup API.

    Copied in ONE step (``pages=-1``), not in batches, and that is the whole
    point. SQLite **restarts a backup from the beginning whenever the source
    is written mid-copy**; with ``pages=100`` there is a restart window every
    batch, so a database under continuous write can never finish. It does not
    fail fast either — it grinds, then errors.

    Measured on a live install 2026-09-13: ``snapshots.db`` (864 MB, written
    every few seconds by the time-travel store) failed with
    ``database is locked``, and the night's backup went from 26 databases /
    1304 MB to 25 / 440 MB. Two thirds of the data by volume, missing, behind
    an alert that said "1 database(s) failed".

    One step takes a single read transaction with no restart window. In WAL
    mode — which these stores use — readers do not block writers, so the cost
    is a longer-held read lock, not a stalled application.
    """
    try:
        from kazma_core.db.sqlite_snapshot import snapshot_to_new_file

        # Whole or absent: rehydrate and the restore read these copies.
        snapshot_to_new_file(src, dest, timeout_s=_DB_BUSY_TIMEOUT_S)
        return True
    except Exception as exc:
        logger.warning("[universal-backup] DB copy failed %s: %s", src.name, exc)
        return False


#: How many failed files a manifest row names; the count is always whole.
_FAILURES_LISTED = 20


def _robust_copytree(src: Path, dest: Path, failures: list[dict[str, str]] | None = None,
                     skip: frozenset[Path] = frozenset(), links: list[Path] | None = None) -> int:
    """Copy a directory tree file-by-file, skipping files that vanish mid-copy.

    LibreOffice conversion runs leave ephemeral cache files (.bin under
    lo-profile/cache/) that can disappear between the directory walk and the
    copy. shutil.copytree aborts the ENTIRE directory on one missing file;
    this one skips individual failures so the real data (content-addressed
    blobs) always lands. Returns the number of files successfully copied. The
    walk is ``real_paths.own_files``: no link and no junction is followed (a
    junction passed ``is_symlink``, and its outside files were in the backup).

    Only a file that VANISHED (``FileNotFoundError``) is skipped quietly.
    Any other failure -- a locked blob (``PermissionError``), a read error --
    is a file the backup does not hold, and goes into *failures* (relative
    path and error) for the manifest and the gap alert (audit 2026-10-26
    AUD-021: they were logged at DEBUG and the backup said ``ok``, so a
    locked document blob was missing from every backup without a word).

    *skip* holds files the backup takes another way: a database nested in an
    asset folder, copied consistently into ``dbs/``, and its sidecars
    (FA-267: it was copied a second time here, raw, with a live ``-wal``).

    *links* gets every link left out (``backup.data_files``): the caller names
    them.
    """
    from kazma_core.backup.data_files import links_below
    from kazma_core.workspace.real_paths import own_files

    if failures is None:
        failures = []
    dest.mkdir(parents=True, exist_ok=True)
    unread: list[Path] = []
    folders: list[Path] = []
    count = 0
    for item in own_files(
            src, unreadable=unread, folders_seen=folders,
            keep=lambda p: not _should_exclude(p.name) and not (skip and p.resolve() in skip)):
        target = dest / item.relative_to(src)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            count += 1
        except FileNotFoundError as exc:
            logger.debug("[universal-backup] skipped ephemeral file %s: %s", item.name, exc)
        except OSError as exc:  # recorded, never swallowed
            logger.warning("[universal-backup] could not copy %s: %s", item, exc)
            failures.append({"path": item.relative_to(src).as_posix(),
                             "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    if links is not None:
        links += links_below(folders, keep=lambda p: not _should_exclude(p.name))
    for folder in folders:  # an empty folder is a person's too
        (dest / folder.relative_to(src)).mkdir(parents=True, exist_ok=True)
    for folder in unread:
        if os.path.lexists(folder):
            logger.warning("[universal-backup] could not read the folder %s", folder)
            failures.append({"path": folder.relative_to(src).as_posix(), "error": "the folder could not be read"})
    return count


def _links_row(links: list[Path], root: Path, folder: Path) -> dict[str, Any]:
    """The links a copy left out, for the row of their *folder* (which may be
    a link itself): each one's path in *root*, and whether it leads to files
    the backup does not hold."""
    from kazma_core.backup.data_files import leads_out
    from kazma_core.workspace.real_paths import real_path

    if not links:
        return {}
    return {"links_left_out": [{"path": link.relative_to(root).as_posix(), "leads_to": str(real_path(link)),
                                "leads_out": leads_out(link, root) and leads_out(link, folder)} for link in links]}


def _links_left_out(assets: list[dict[str, Any]], root_artifacts: dict[str, Any]) -> dict[str, Any]:
    """The manifest's row of every link left out, taken out of the rows of
    their folders, and the one WARNING that names them."""
    from kazma_core.backup.data_files import NAMED, named

    found = [link for row in (*assets, *root_artifacts.get("artifacts", [])) for link in row.pop("links_left_out", ())]
    if found:
        logger.warning("[universal-backup] %d link(s) are left out (a backup follows none below the data folder): %s",
                       len(found), named([link["path"] for link in found]))
    out = {link["path"]: link["leads_to"] for link in found if link["leads_out"]}
    return {"count": len(found), "items": [link["path"] for link in found][:NAMED], "leading_out": out}


def _links_paged_before(dest: Path) -> dict[str, str]:
    """The links whose page was really sent, each with where it led then
    (``links_left_out.paged``), as the newest earlier backup that can be read
    remembers them. The alert pages a link once, and again when it leads
    elsewhere; the manifest and the log name it at every backup."""
    try:
        earlier = sorted((d for d in dest.parent.iterdir() if d != dest and (d / "manifest.json").is_file()),
                         key=lambda d: d.name, reverse=True)
    except OSError:
        return {}
    for folder in earlier:
        try:
            paged = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["links_left_out"]["paged"]
            return {str(path): str(target) for path, target in paged.items()}
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            continue  # unreadable, or from before: the one before it remembers
    return {}


def _rebuilt_dirs() -> set[Path]:
    """Folders under the data dir that are rebuilt, never restored.

    The Knowledge Library's vectors (a live Chroma database): a file copy of
    it can be torn mid-write, and a torn one would not open after a restore,
    leaving meaning search off. Without it, the knowledge vector repair sweep
    re-embeds every chunk from the Knowledge database, which IS backed up.
    """
    from kazma_core.documents.ocr.neural_models import default_model_directory
    from kazma_core.paths import vector_memory_path

    # The neural OCR models (230 MB) are re-installed from their pinned
    # sources (store_registry: "models"); a backup copy is only weight.
    return {Path(vector_memory_path()).resolve(), default_model_directory().parent.resolve()}


def _copy_assets(src: Path, dest: Path) -> list[dict[str, Any]]:
    """Copy all non-DB files and directories (recursive) excluding backups."""
    from kazma_core.store_registry import kept_out_of_backups

    copied: list[dict[str, Any]] = []
    rebuilt = _rebuilt_dirs()
    # The databases ``dbs/`` holds, nested ones included, and what sits
    # beside them: never copied a second time, raw (FA-267).
    held = frozenset(
        Path(str(db.resolve()) + suffix)
        for db in selectable_databases(src)
        for suffix in ("", "-wal", "-shm", "-journal")
    )
    # What the registry keeps out (the server's held writer lock: copying it
    # failed with "Permission denied" at every backup, 2026-10-15), by name
    # or by pattern: an exact-name set never matched ``.migrate-*``, and a
    # migration's leftover staging folder (the vault key in its meta.env)
    # went into the plain offsite copy (audit 2026-11-10).
    for item in sorted(src.iterdir()):
        if _should_exclude(item.name, is_dir=item.is_dir()) or kept_out_of_backups(item.name):
            continue
        if item.is_dir() and item.resolve() in rebuilt:
            copied.append({"path": item.name, "type": "rebuilt", "files": 0})
            continue
        # Skip *.db files — they're handled by _backup_dbs.
        if item.is_file() and item.suffix == ".db":
            continue
        rel = item.name
        target = dest / rel
        try:
            if item.is_dir():
                failures: list[dict[str, str]] = []
                links: list[Path] = []
                count = _robust_copytree(item, target, failures, held, links)
                row: dict[str, Any] = {"path": rel, "type": "dir", "files": count, **_links_row(links, src, item)}
                if failures:
                    row["failed"] = len(failures)
                    row["failures"] = failures[:_FAILURES_LISTED]
                copied.append(row)
            else:
                shutil.copy2(item, target)
                copied.append({"path": rel, "type": "file", "size": item.stat().st_size})
        except Exception as exc:
            logger.warning("[universal-backup] asset copy failed %s: %s", rel, exc)
            copied.append({"path": rel, "type": "error", "error": str(exc)[:200]})
    return copied


def _backup_postgres(dest_dir: Path) -> dict[str, Any] | None:
    """Delegate to pg_backup for a Postgres dump, then copy into the universal folder."""
    try:
        from kazma_core.db.pg_backup import perform_pg_backup, pg_backup_enabled

        if not pg_backup_enabled():
            return None
        dump_path = perform_pg_backup()
        if dump_path is None:
            return {"ok": False, "error": "pg_dump produced no file"}
        pg_dest = dest_dir / "postgres.dump"
        shutil.copy2(dump_path, pg_dest)
        return {"ok": True, "path": "postgres.dump", "size": pg_dest.stat().st_size}
    except Exception as exc:
        logger.warning("[universal-backup] Postgres dump failed: %s", exc)
        return {"ok": False, "error": str(exc)[:200]}


# A zip takes seconds to minutes. Anything still .tmp an hour later belongs
# to a process that is not coming back.
_TMP_ORPHAN_AGE_S = 3600


def _sweep_orphaned_tmp(root: Path) -> int:
    """Delete .zip.tmp archives left behind by a killed process.

    _zip_backup_dir cleans up in a finally, which covers an exception but
    NOT a kill -- and the Postgres path had the identical hole, where four
    interrupted dumps had quietly accumulated 3.83 GB because retention
    only ever matched finished files. Same shape, same fix, before this one
    grows too.
    """
    removed = 0
    cutoff = time.time() - _TMP_ORPHAN_AGE_S
    try:
        for tmp in root.glob(".*.zip.tmp"):
            try:
                if tmp.stat().st_mtime < cutoff:
                    size = tmp.stat().st_size
                    tmp.unlink()
                    removed += 1
                    logger.warning(
                        "[universal-backup] swept orphaned archive %s (%.0f MB)",
                        tmp.name, size / (1024 * 1024),
                    )
            except OSError:
                logger.debug("[universal-backup] could not sweep %s", tmp.name)
    except Exception:  # noqa: BLE001
        logger.debug("[universal-backup] temp sweep failed", exc_info=True)
    return removed


def _file_failures(
    assets: list[dict[str, Any]], root_artifacts: dict[str, Any]
) -> tuple[int, list[str]]:
    """Files the backup does not hold, and the first few of their paths.

    Read from the asset rows and the root artifacts: a whole entry that
    failed counts once, a folder counts every file it could not copy.
    """
    count = 0
    examples: list[str] = []
    rows = [*assets, *root_artifacts.get("artifacts", [])]
    env = root_artifacts.get("env") or {}
    if env.get("error"):
        rows.append({"path": ".env", "type": "error"})
    for row in rows:
        if row.get("type") == "error" or row.get("error"):
            count += 1
            examples.append(str(row.get("path")))
        failed = int(row.get("failed") or 0)
        if failed:
            count += failed
            examples += [f"{row.get('path')}/{f.get('path')}" for f in row.get("failures", [])]
    return count, examples[:_FAILURES_LISTED]


def _manifest_complete(manifest: dict[str, Any]) -> bool:
    """Did this backup hold everything it set out to copy?

    Read from ``complete`` (written since audit 2026-10-26 AUD-021); an older
    manifest is judged by what it recorded: no failed database, no asset
    entry that failed.
    """
    if "complete" in manifest:
        return bool(manifest["complete"])
    dbs = manifest.get("databases") or {}
    if int(dbs.get("failed") or 0):
        return False
    return not any(row.get("type") == "error" for row in manifest.get("assets") or [])


def _newest_complete(backups: list[Path]) -> Path | None:
    """The newest backup folder whose manifest says it is complete."""
    for candidate in backups:
        manifest_path = candidate / "manifest.json"
        if not candidate.is_dir() or not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("[universal-backup] unreadable manifest %s: %s", manifest_path, exc)
            continue
        if isinstance(manifest, dict) and _manifest_complete(manifest):
            return candidate
    return None


def _prune(retention: int) -> int:
    """Delete oldest universal backups beyond retention. Returns count deleted.

    The newest COMPLETE backup is never pruned, whatever its age (audit
    2026-10-26 AUD-021): retention counted partial backups, so seven partial
    runs in a row rotated out the last backup that held everything.
    """
    base = _universal_dir()
    backups = sorted(base.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    keep_complete = _newest_complete(backups)
    deleted = 0
    for stale in backups[retention:]:
        if stale == keep_complete:
            logger.info(
                "[universal-backup] keeping %s past retention: the newest complete backup",
                stale.name,
            )
            continue
        try:
            if stale.is_dir():
                # _rmtree_force handles Windows read-only/locked files; plain
                # shutil.rmtree fails with WinError 145 and silently skipped
                # every prune on Windows.
                _rmtree_force(stale)
            else:
                # .zip archives from archive_universal_backup count against
                # retention too (previously immortal — rmtree raised
                # NotADirectoryError on them and the UI delete refused files).
                stale.unlink(missing_ok=True)
            deleted += 1
        except Exception:
            logger.debug("[universal-backup] could not prune %s", stale.name, exc_info=True)
    deleted += _sweep_orphaned_tmp(_universal_dir())
    return deleted


def _read_retention() -> int:
    """Live-read the backup retention (env override → ``backups.retention``).

    Mirrors pg_backup's reader: ``KAZMA_BACKUP_RETENTION`` wins, then the
    ConfigStore key, then the default of 7. Clamped to >= 1, never raises.
    """
    try:
        env = (os.environ.get("KAZMA_BACKUP_RETENTION") or "").strip()
        if env:
            return max(1, int(env))
        from kazma_core.config_store import get_config_store

        val = get_config_store().get("backups.retention")
        if val is not None:
            return max(1, int(val))
    except Exception:
        logger.debug("[universal-backup] retention read failed", exc_info=True)
    return _DEFAULT_RETENTION


# Offsite failure is a slow-moving condition, not an incident: it stays
# broken until a human re-authorises. Six hours between reminders is often
# enough to be impossible to miss and rare enough not to be tuned out.
_OFFSITE_ALERT_COOLDOWN_S = 6 * 3600


def _cloud_copy_missing() -> str:
    """Why the encrypted cloud copy, switched on, gets no copy this run, or
    "": it has no bucket (the S3 card's key, secret or bucket is gone since
    it was switched on). Never raises."""
    from kazma_core.backup import encrypted_cloud
    from kazma_core.db.pg_helpers import store_errors

    try:
        if not encrypted_cloud.switched_on() or encrypted_cloud.repo_for_backup():
            return ""
    except store_errors():
        return ""  # repo_for_backup said it, and the page shows "unreadable"
    _dest, problem = encrypted_cloud.destination()
    return (f"the Encrypted cloud copy is switched on, but the S3 / Backblaze B2 card has no "
            f"usable bucket ({problem}): no encrypted copy left this machine")


def _zip_state(dest: Path) -> str:
    """What this backup's unencrypted copy did, from its manifest's
    ``offsite`` (written before the restic copies): ``ok``, ``skipped``
    (switched off, or nowhere to go) or ``failed`` (also when it cannot be
    read)."""
    try:
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "failed"
    offsite = manifest.get("offsite") if isinstance(manifest, dict) else None
    if not isinstance(offsite, dict):
        return "failed"
    if offsite.get("ok"):
        return "ok"
    return "skipped" if offsite.get("skipped") else "failed"


def _backup_complete(dest: Path) -> bool:
    """Did the backup in *dest* hold everything (its manifest,
    :func:`_manifest_complete`)? False when the manifest cannot be read."""
    try:
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and _manifest_complete(manifest)


def _alert_cloud_copy_failed(error: str, zip_state: str) -> None:
    """Say that the encrypted cloud copy failed, as bad as it is. While the
    unencrypted zip went, a missed snapshot (warn); with the zip switched off
    it was the one copy that leaves the machine: "local only" (critical,
    ``backup.offsite_failed``). With the zip failing too, its own
    ``backup.offsite_failed`` says "local only" and this adds the missed
    snapshot."""
    if zip_state != "skipped":
        _alert_snapshot_failed("cloud", error, zip_went=zip_state == "ok")
        return
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert(
        "backup.offsite_failed",
        "Backups are LOCAL ONLY -- the encrypted cloud copy is failing.",
        f"{str(error or 'unknown error')[:300]} The unencrypted copy is off, so no copy of this "
        "backup left the machine. Settings -> Backup -> Encrypted cloud copy: Test the cloud copy "
        "shows what is wrong; the next backup (6 h) tries again.",
        severity="critical",
        cooldown_s=_OFFSITE_ALERT_COOLDOWN_S,
    )


def _snapshot_to_restic(dest: Path) -> dict[str, Any] | None:
    """Snapshot the finished backup into the restic repositories.

    Runs AFTER the manifest is written, so the snapshot contains a complete,
    self-describing backup rather than a directory mid-assembly.

    Additive on purpose. The existing local generations and offsite zip keep
    running untouched until a restore has been rehearsed twice -- a migration
    is precisely when you want the old copies, and cutting over before the
    new path has proven itself is how a backup rewrite loses data.

    The encrypted cloud copy (``cloud``) keeps its outcome for the page
    (``encrypted_cloud.LAST_COPY_KEY``). A failed one is a warning here only
    while the plain zip still went (the manifest's ``offsite``,
    :func:`_zip_state`); with the zip switched off it was the only way off
    the machine and is said as "local only" (:func:`_alert_cloud_copy_failed`).
    Switched on with nowhere to go, or with no restic or passphrase, it is a
    failed copy too, never a silent one.

    Never raises: the backup has already succeeded by this point.
    """
    zip_state = _zip_state(dest)
    try:
        from kazma_core.backup import encrypted_cloud
        from kazma_core.backup.restic_repo import (
            backup as restic_backup,
        )
        from kazma_core.backup.restic_repo import (
            ensure_password,
            repo_paths,
            restic_available,
        )

        paths = repo_paths()
        missing_cloud = _cloud_copy_missing()
        cloud_on = "cloud" in paths or bool(missing_cloud)

        def _no_cloud_copy(why: str) -> dict[str, Any]:
            encrypted_cloud.record_copy(encrypted_cloud.LAST_COPY_KEY, False, error=why)
            logger.warning("[universal-backup] no encrypted cloud copy: %s", why)
            _alert_cloud_copy_failed(why, zip_state)
            return {"ok": False, "error": why}

        if not restic_available():
            if cloud_on:
                return {"cloud": _no_cloud_copy(missing_cloud or "restic is not installed")}
            return None
        password, _ = ensure_password()
        if not password:
            from kazma_core.backup.restic_repo import alert_missing_password

            alert_missing_password("universal backup")
            if cloud_on:
                return {"skipped": "no restic passphrase",
                        "cloud": _no_cloud_copy(missing_cloud or "no restic passphrase")}
            return {"skipped": "no restic passphrase"}

        out: dict[str, Any] = {}
        # The folder the owner chose (a USB disk...): said once when it is
        # missing and once when it is back; repo_paths lists it only when it
        # is there (backup.folder_copy).
        from kazma_core.backup.folder_copy import note_presence

        if note_presence() == "missing":
            out["folder"] = {"ok": False, "skipped": "missing"}
        if missing_cloud:
            out["cloud"] = _no_cloud_copy(missing_cloud)
        for name, repo in paths.items():
            if not repo:
                continue
            if name == "cloud":
                _set_progress("offsite", detail="Encrypted cloud copy…")
            tags = ["kazma", "universal"]
            if name == "cloud":
                # Its retention keeps the newest complete backup whatever the
                # count (encrypted_cloud.snapshots_to_forget): say which it is.
                tags.append(encrypted_cloud.COMPLETE if _backup_complete(dest) else encrypted_cloud.INCOMPLETE)
            res = restic_backup(repo, password, [str(dest)], tags=tags)
            out[name] = res.as_dict()
            if name == "cloud":
                encrypted_cloud.record_copy(
                    encrypted_cloud.LAST_COPY_KEY, res.ok and not res.skipped, error=res.error or res.skipped,
                    interrupted=res.interrupted, generation=dest.name,
                    snapshot_id=str(res.detail.get("snapshot_id") or ""))
            if res.ok:
                # Success was silent, so the firing ledger read "restic
                # snapshot: never" while snapshots were being taken every
                # night. A mechanism that only speaks when it breaks cannot
                # be told apart from one that is not running at all.
                logger.info("[universal-backup] restic %s snapshot ok: %s",
                            name, res.detail.get("snapshot_id") or "(no id)")
            elif res.interrupted:
                logger.info("[universal-backup] restic %s: %s", name, res.error[:200])
            else:
                logger.warning("[universal-backup] restic %s failed: %s",
                               name, res.error[:200])
                if name == "cloud":
                    _alert_cloud_copy_failed(res.error, zip_state)
                else:
                    _alert_snapshot_failed(name, res.error)
        return out or None
    except Exception:  # noqa: BLE001 -- must never fail a completed backup
        logger.warning("[universal-backup] restic snapshot failed", exc_info=True)
        return {"ok": False, "error": "restic snapshot raised"}


def _alert_snapshot_failed(name: str, error: str, *, zip_went: bool = True) -> None:
    """Say when a restic repository missed a snapshot.

    It was a WARNING line only: on 2026-09-28 the offsite repository missed a
    snapshot (another restic run held its lock) and nobody was told. Not
    critical -- the local generations and the offsite zip still ran -- but a
    repository that keeps failing is one that stops protecting you.
    """
    try:
        from kazma_core.observability.ops_alerts import alert

        alert(
            "backup.restic_snapshot_failed",
            f"The {name} restic repository missed a snapshot.",
            f"{str(error or 'unknown error')[:300]} "
            + ("The local generations and the offsite zip still ran; " if zip_went
               else "The local generations still ran; ")
            + "the next backup (6 h) tries again.",
            severity="warn",
            cooldown_s=12 * 3600,
        )
    except Exception:  # noqa: BLE001 -- alerting must never fail a backup
        logger.warning("[universal-backup] restic snapshot alert failed", exc_info=True)


def _failed_db_headline(db_fail: int, failed_dbs: list[dict[str, Any]]) -> str:
    """Name the databases and the volume, not just the count.

    "1 database(s) failed to back up" is true and useless: it reads as 96% of
    26 covered. The one that failed on the live install held two thirds of the
    backup by size. An operator cannot judge the blast radius from a count.
    """
    names = [str(d.get("path") or "?") for d in failed_dbs][:3]
    listed = ", ".join(names) or "unknown"
    if len(failed_dbs) > 3:
        listed += f" (+{len(failed_dbs) - 3} more)"
    missing = sum(int(d.get("missing_bytes") or 0) for d in failed_dbs)
    if missing:
        return (
            f"{db_fail} database(s) failed to back up: {listed} — "
            f"{missing / (1024 * 1024):.0f} MB not saved."
        )
    return f"{db_fail} database(s) failed to back up: {listed}."


def _alert_on_backup_gaps(
    offsite: dict[str, Any],
    db_fail: int,
    failed_dbs: list[dict[str, Any]] | None = None,
    files_failed: int = 0,
    file_examples: list[str] | None = None,
    links_out: list[str] | None = None,
) -> bool:
    """Tell the operator when a backup silently stopped protecting them.
    Whether the alert that names *links_out* was sent.

    Live, 2026-08-28: 29 of 29 universal backups had
    ``offsite.ok == False`` -- "Token has been expired or revoked" -- going
    back over a day. Every backup was local-only, so one disk failure would
    have taken the data AND all 29 generations with it. _offsite_sync's own
    docstring calls itself "The ONLY protection against disk death".

    Nothing said so. The failure was recorded faithfully in a JSON file
    nobody reads, which is the exact shape of the silent failures the
    alerting layer was built for -- the backup path simply predated it.

    Fail-open, like everything else here: an alerting problem must never
    turn a completed backup into a failed one.
    """
    failed_dbs = failed_dbs or []
    sent = False
    try:
        from kazma_core.observability.ops_alerts import alert

        if db_fail:
            alert(
                "backup.databases_failed",
                _failed_db_headline(db_fail, failed_dbs),
                (
                    "The local backup is incomplete. A database written "
                    "continuously can starve the copy — check for a long-held "
                    "write lock on the named store, then disk space."
                ),
                severity="critical",
            )
        if files_failed or links_out:
            # Audit 2026-10-26 AUD-021: a file the copy could not read (a
            # locked document blob) was logged at DEBUG and the backup said
            # complete. It is a hole in every backup until it is fixed.
            # One alert with the links (one key, so one cooldown): files a
            # link leads to are in no backup either.
            from kazma_core.backup.data_files import named

            titles, details = [], []
            if files_failed:
                listed = ", ".join((file_examples or [])[:3]) or "unknown"
                titles.append(f"{files_failed} file(s) are missing from the backup: {listed}.")
                details.append(
                    "The copy could not read them (a lock held by another "
                    "program, or permissions). The backup is incomplete until "
                    "they copy; the newest complete backup is kept meanwhile."
                )
            if links_out:
                titles.append(f"The backup leaves out {len(links_out)} link(s): {named(links_out, most=3)}.")
                details.append(
                    "A link inside the data folder is not followed, so the files it leads to are in no "
                    "backup. Move them into the data folder, or back them up apart. Each link is paged "
                    "once; every backup's manifest names them."
                )
            sent = alert(
                "backup.files_failed",
                " ".join(titles),
                " ".join(details),
                severity="warn",
                cooldown_s=_OFFSITE_ALERT_COOLDOWN_S,
            )
        if offsite.get("skipped"):
            return sent  # deliberately disabled -- not a failure
        if offsite.get("ok") and offsite.get("prune_error"):
            # The copy was made; the old ones were not deleted. Every run
            # adds one, so the remote grows until this is fixed -- the shape
            # of 2026-11-03, when Kazma kept every copy and the owner deleted
            # them by hand.
            alert(
                "backup.offsite_prune_failed",
                "Old offsite backup copies could not be deleted.",
                f"{str(offsite.get('prune_error'))[:300]} "
                "This run's copy was uploaded. The copies past "
                "backups.offsite.keep stay on the remote until a later run "
                "deletes them, so it keeps growing until this is fixed.",
                severity="warn",
                cooldown_s=_OFFSITE_ALERT_COOLDOWN_S,
            )
        if offsite.get("ok") and offsite.get("fallback_used"):
            # Offsite protection is intact, so this is not critical -- but a
            # silently-degraded primary is how you end up with one path left
            # and no idea. Warn, and say which half is broken.
            alert(
                "backup.offsite_degraded",
                "Offsite backups are running on the FALLBACK path only.",
                f"The primary provider failed: "
                f"{str(offsite.get('primary_error') or '')[:200]} "
                f"rclone succeeded, so backups are still going offsite. "
                "Fix the primary before the fallback is the only thing left.",
                severity="warn",
                cooldown_s=_OFFSITE_ALERT_COOLDOWN_S,
            )
            return sent
        if not offsite.get("ok"):
            alert(
                "backup.offsite_failed",
                "Backups are LOCAL ONLY -- the offsite copy is failing.",
                f"{str(offsite.get('error') or 'unknown error')[:300]} "
                "A single disk failure would take the data and every backup "
                "generation with it. Re-authorise the cloud provider in "
                "Settings to restore offsite protection.",
                severity="critical",
                cooldown_s=_OFFSITE_ALERT_COOLDOWN_S,
            )
    except Exception:  # noqa: BLE001 -- alerting must never fail a backup
        logger.warning("[universal-backup] backup-gap alert failed", exc_info=True)
    return sent


def perform_universal_backup(
    *, retention: int | None = None, trigger: str = "auto"
) -> dict[str, Any]:
    """Back up EVERYTHING: all kazma-data SQLite DBs + assets + Postgres dump.

    Creates ``kazma-data/backups/universal/<timestamp>/`` containing:
    - ``dbs/`` — all ``*.db`` files (WAL-safe via sqlite3.backup API)
    - ``assets/`` — all non-DB files/dirs (attachments, document-store,
      workspace, exports, etc.)
    - ``postgres.dump`` — Postgres shared-state tables (when configured)
    - ``manifest.json`` — itemised listing with sizes

    ``retention`` defaults to the live ``backups.retention`` config
    (env ``KAZMA_BACKUP_RETENTION``), falling back to 7. Returns a summary
    dict. Never raises — the 24h loop depends on this.
    """
    started = time.time()
    ts = int(time.time())
    data = _data_dir()
    dest = _universal_dir() / str(ts)

    # Guard against concurrent universal backups — the 24h auto loop and a
    # manual "Back Up Now" click can fire within seconds of each other.
    # Lock held across check + phase flip: the old check-then-act let both
    # threads observe "idle" and run two full concurrent copies.
    with _backup_lock:
        _phase = _backup_progress.get("phase")
        _started_ts = _backup_progress.get("started_ts")

        # A run that died mid-backup (process kill) leaves a mid phase
        # forever; anything older than 30 min is treated as crashed so the
        # cadence can never brick.
        _crashed = backup_progress_is_stale(_backup_progress)
        if _phase not in ("idle", "done", "error") and not _crashed:
            # Decided BEFORE any cleanup (audit 2026-10-26 AUD-020): the
            # cleanup below deletes every folder without a manifest, and the
            # live run's folder has none until it finishes. A queued run
            # arriving mid-copy deleted the running backup's folder, then
            # answered "already running"; the first run then recorded as
            # saved databases whose files were gone.
            logger.info(
                "[universal-backup] already running (phase=%s) — skipping",
                _phase,
            )
            return {
                "ok": False,
                "error": "A universal backup is already running",
                "phase": _phase,
            }
        if _crashed:
            logger.warning(
                "[universal-backup] previous run (phase=%s, started %.0fs ago) never "
                "completed — treating as crashed and starting a new backup",
                _phase,
                time.time() - _started_ts,
            )

        # No live run: clean up incomplete backups from interrupted runs
        # (server restart while a backup was in progress). Any dir without a
        # manifest.json is incomplete. Inside the lock, so a run starting
        # concurrently cannot begin its folder in between.
        try:
            base = _universal_dir()
            if base.is_dir():
                for old in base.iterdir():
                    if old.is_dir() and old != dest and not (old / "manifest.json").is_file():
                        logger.info("[universal-backup] cleaning incomplete dir %s", old.name)
                        with contextlib.suppress(OSError):  # the next run tries again; the others go now
                            _rmtree_force(old)
        except OSError:
            logger.debug("[universal-backup] incomplete cleanup failed", exc_info=True)
        _set_progress("databases", detail="Preparing backup…", started_ts=time.time())

    (dest / "dbs").mkdir(parents=True, exist_ok=True)
    (dest / "assets").mkdir(parents=True, exist_ok=True)

    # 1. All SQLite databases (WAL-safe).
    _set_progress("databases", detail="Copying databases…", total=0, done=0)
    db_results: list[dict[str, Any]] = []
    db_files = sorted(selectable_databases(data))
    # Exclude any .db inside backups/ or excluded dirs.

    db_ok = db_fail = 0
    for i, db in enumerate(db_files):
        rel = db.relative_to(data)
        _set_progress("databases", detail=f"DB {i+1}/{len(db_files)}: {rel.name}",
                       total=len(db_files), done=i)
        db_dest = dest / "dbs" / rel
        db_dest.parent.mkdir(parents=True, exist_ok=True)
        if _backup_one_db(db, db_dest):
            db_ok += 1
            db_results.append({
                "path": str(rel),
                "size": db_dest.stat().st_size,
                # What the SOURCE held, so the drill can tell a backup that
                # lost everything from a faithful copy of an empty file.
                # `integrity_check` passes on both and they look identical
                # from the backup side; only the source settles it, and only
                # at the moment of copying (an offsite restore has no live
                # data dir to consult later).
                "source_tables": _table_count(db),
            })
        else:
            db_fail += 1
            # Record the size that did NOT make it. "1 of 26 failed" reads as
            # 96% covered; on the live install that one database was 864 MB of
            # 1304 MB. A count is the wrong unit for "how much is missing".
            try:
                missing_bytes = db.stat().st_size
            except OSError:
                missing_bytes = 0
            db_results.append({
                "path": str(rel),
                "error": "backup failed",
                "missing_bytes": missing_bytes,
            })
    _set_progress("databases", detail=f"Databases done ({db_ok} ok, {db_fail} failed)",
                   total=len(db_files), done=len(db_files))

    # 2. All non-DB assets (attachments, document-store, workspace, etc.).
    _set_progress("assets", detail="Copying assets (attachments, document-store, workspace)…")
    asset_results = _copy_assets(data, dest / "assets")
    _set_progress("assets", detail=f"Assets done ({len(asset_results)} groups)")
    # The restore's note, carried by the backup itself: a restore lays its
    # assets out as the data folder, so the restored install's first start
    # pauses X and voids an owner override accepted before (backup.restore_marker).
    from kazma_core.backup import restore_marker

    try:
        restore_marker.write(dest / "assets", source="backup", generation=ts)
        restore_note = True
    except OSError:
        logger.warning("[universal-backup] the restore's note could not be written: a restore of this "
                       "backup would start with X as it was", exc_info=True)
        restore_note = False

    # 2.5 Install-root .env + root work artifacts (backup-audit gap #1/#3):
    # .env holds the vault key — without it the backed-up encrypted vault is
    # unrecoverable; research/ & co. are deliverables no other sweep covers.
    _set_progress("assets", detail="Copying .env + root artifacts…")
    root_artifacts = _copy_root_artifacts(dest)
    # Every copy of a secret file -- the vault, an env file, a passphrase --
    # readable by this account only, whatever the backups folder grants.
    from kazma_core.security.file_access import restrict_secret_files

    secrets_open = restrict_secret_files(dest)

    # 3. Postgres dump — SKIP (the native_pg_backup task already dumps PG
    # separately into backups/pg/. Running it here was redundant (two pg_dump
    # calls) and added 3-5s of I/O. The PG dump is listed in the manifest as
    # "handled by native_pg_backup" for documentation.
    # 3b. Graph memory. Neo4j lives in a Docker volume, and nothing here
    # walks Docker volumes -- so 323 nodes of graph memory sat in no backup
    # at all until 2026-08-29. Self-disabling when Neo4j is not the
    # configured graph backend.
    _set_progress("graph", detail="Exporting graph memory…")
    try:
        from kazma_core.backup.neo4j_backup import export_graph

        graph_result = export_graph(dest).as_dict()
    except Exception as exc:  # noqa: BLE001 -- a graph failure must not lose the rest
        logger.warning("[universal-backup] graph export failed", exc_info=True)
        graph_result = {"ok": False, "error": str(exc)[:300]}

    _set_progress("manifest", detail="Writing manifest…")
    pg_result = _pg_dump_state()

    # 4. Offsite sync (backup-audit gap #2): the finished backup is zipped
    # into ONE archive and uploaded as a single file. Fail-open — the local
    # backup stays authoritative. The manifest is written first (with a
    # placeholder offsite entry) so the archive contains it; the local
    # manifest is then rewritten with the real cloud result, which the UI
    # reads to badge backups as ☁ Cloud.
    # The settings are read once, by _offsite_sync, which says when it
    # uploads: a second read here logged an unreadable store twice a run.
    _set_progress("offsite", detail="Offsite copy…")
    elapsed = round(time.time() - started, 1)
    # Complete means every database AND every file landed (audit 2026-10-26
    # AUD-021): retention keeps the newest complete backup whatever its age.
    links_left = _links_left_out(asset_results, root_artifacts)
    # A link not paged yet, or that leads elsewhere since: what was paged
    # before and is still so is remembered, the rest when its page is sent.
    paged_before = _links_paged_before(dest)
    links_left["paged"] = {path: target for path, target in links_left["leading_out"].items()
                           if paged_before.get(path) == target}
    links_new = {path: target for path, target in links_left["leading_out"].items() if path not in links_left["paged"]}
    files_failed, file_examples = _file_failures(asset_results, root_artifacts)
    complete = db_fail == 0 and files_failed == 0 and restore_note
    manifest: dict[str, Any] = {
        "timestamp": ts,
        "version": 1,
        "trigger": trigger,
        "elapsed_seconds": elapsed,
        "complete": complete,
        "databases": {"ok": db_ok, "failed": db_fail, "items": db_results},
        "files": {"failed": files_failed, "examples": file_examples},
        "links_left_out": links_left,
        "assets": asset_results,
        "restore_note": restore_note,
        "root_artifacts": root_artifacts,
        "secret_files_not_restricted": secrets_open,
        "postgres": pg_result,
        "graph": graph_result,
        "offsite": {"status": "pending", "note": "cloud upload in flight at archive time"},
    }
    manifest_path = dest / "manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    offsite = _offsite_sync(dest)
    # Final elapsed includes the cloud upload; the zip's embedded manifest
    # keeps the local-build elapsed it was written with.
    elapsed = round(time.time() - started, 1)
    manifest["elapsed_seconds"] = elapsed
    manifest["offsite"] = offsite
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    restic_result = _snapshot_to_restic(dest)
    if restic_result:
        manifest["restic"] = restic_result
        atomic_write_text(manifest_path, json.dumps(manifest, indent=2))
    if _alert_on_backup_gaps(
        offsite, db_fail, [r for r in db_results if r.get("error")],
        files_failed=files_failed, file_examples=file_examples,
        links_out=list(links_new),
    ) and links_new:
        links_left["paged"].update(links_new)
        atomic_write_text(manifest_path, json.dumps(manifest, indent=2))

    # 6. Prune old backups (live-configured retention, env override, >= 1).
    keep = max(1, retention if retention is not None else _read_retention())
    pruned = _prune(keep)

    total_size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    size_mb = round(total_size / (1024 * 1024), 1)
    summary: dict[str, Any] = {
        # Never ``True`` over a failed database or file (audit 2026-10-26
        # AUD-021, AGENTS.md §27): an incomplete backup says so.
        "ok": complete,
        "complete": complete,
        "backup_dir": str(dest),
        "timestamp": ts,
        "trigger": trigger,
        "databases_ok": db_ok,
        "databases_failed": db_fail,
        "files_failed": files_failed,
        "assets_copied": len(asset_results),
        "postgres": pg_result.get("ok") if pg_result else None,
        "total_size_mb": size_mb,
        "elapsed_seconds": elapsed,
        "pruned": pruned,
        "env_backed_up": bool(root_artifacts.get("env") and not root_artifacts["env"].get("error")),
        "root_artifacts": [a.get("path") for a in root_artifacts.get("artifacts", [])],
        "offsite": offsite,
        # The encrypted cloud copy's outcome (None when it is off).
        "cloud": (restic_result or {}).get("cloud"),
    }
    logger.info(
        "[universal-backup] complete: %d DBs, %d asset groups, %.1f MB, %.1fs, pruned %d",
        db_ok, len(asset_results), size_mb, elapsed, pruned,
    )
    if not complete:
        summary["error"] = (
            f"Incomplete backup: {db_fail} database(s) and {files_failed} file(s) not saved"
        )
        logger.warning("[universal-backup] %s", summary["error"])
    _set_progress("done",detail=f"Complete: {db_ok} DBs, {size_mb} MB, {elapsed}s",
                   result=summary)
    return summary


def list_universal_backups() -> list[dict[str, Any]]:
    """List all universal backups (newest first) for the UI."""
    base = _universal_dir()
    if not base.is_dir():
        return []
    backups: list[dict[str, Any]] = []
    for d in sorted(base.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir():
            continue
        manifest_path = d / "manifest.json"
        # Always set defaults so the UI never shows "undefined".
        entry: dict[str, Any] = {
            "dir": d.name,
            "timestamp": int(d.name) if d.name.isdigit() else 0,
            "size_mb": round(
                sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / (1024 * 1024), 1
            ),
            "databases_ok": 0,
            "databases_failed": 0,
            "assets": 0,
            "postgres": False,
            "elapsed": 0,
            "incomplete": not manifest_path.is_file(),
            "trigger": "auto",
            "archived": (d.parent / f"{d.name}.zip").is_file(),
            "cloud_encrypted": False,
        }
        if manifest_path.is_file():
            try:
                m = json.loads(manifest_path.read_text(encoding="utf-8"))
                entry["databases_ok"] = m.get("databases", {}).get("ok", 0)
                entry["databases_failed"] = m.get("databases", {}).get("failed", 0)
                entry["assets"] = len(m.get("assets", []))
                entry["postgres"] = (m.get("postgres") or {}).get("ok", False)
                entry["elapsed"] = m.get("elapsed_seconds", 0)
                entry["trigger"] = m.get("trigger", "auto")
                # Cloud sync status from the manifest (written after the sync).
                offsite = m.get("offsite") or {}
                entry["cloud_synced"] = bool(offsite.get("ok"))
                entry["cloud_remote"] = offsite.get("remote", "")
                # The encrypted cloud copy (restic's "cloud" repository): a
                # backup whose zip is off is not "local only" when it went.
                cloud = (m.get("restic") or {}).get("cloud")
                entry["cloud_encrypted"] = bool(isinstance(cloud, dict) and cloud.get("ok"))
                if not entry["cloud_synced"] and not entry["cloud_encrypted"] and offsite.get("skipped"):
                    entry["cloud_skipped_reason"] = str(offsite.get("skipped", ""))[:80]
            except Exception:
                pass
        backups.append(entry)
    return backups


def latest_universal_backup() -> dict[str, Any] | None:
    """Return the newest universal backup entry, or None."""
    items = list_universal_backups()
    return items[0] if items else None


def _backup_dir_name(dir_name: str) -> str | None:
    """A backup's folder name as this module makes it (its epoch, ASCII
    digits), rebuilt from the number, or None. The old ``^digits$`` match let
    a trailing newline through, and a path was built from the text the
    request sent; the name is now the integer's own text."""
    text = str(dir_name or "")
    if not (text.isascii() and text.isdigit()) or len(text) > 20:
        return None
    return str(int(text))


def delete_universal_backup(dir_name: str) -> dict[str, Any]:
    """Delete a universal backup by its directory name (timestamp)."""
    # Only allow deleting inside backups/universal/ — reject path traversal.
    name = _backup_dir_name(dir_name)
    if name is None:
        return {"ok": False, "error": "Invalid backup name (must be a timestamp)"}
    dir_name = name
    target = _universal_dir() / dir_name
    try:
        if target.is_dir():
            _rmtree_force(target)
        elif target.is_file():
            # .zip archive from archive_universal_backup — deletable too
            # (previously immortal: the is_dir() check refused them).
            target.unlink(missing_ok=True)
        else:
            return {"ok": False, "error": f"Backup '{dir_name}' not found"}
        logger.info("[universal-backup] deleted %s", dir_name)
        return {"ok": True, "deleted": dir_name}
    except Exception as exc:
        # The OS's text names the backup's absolute path: logged, never sent
        # (the Settings page shows "error").
        from kazma_core.errors import described_error

        return {"ok": False, "error": described_error("some of its files could not be removed", exc)}


def archive_universal_backup(dir_name: str) -> dict[str, Any]:
    """Archive a universal backup into a single .zip for download/transfer."""
    import zipfile
    name = _backup_dir_name(dir_name)
    if name is None:
        return {"ok": False, "error": "Invalid backup name (must be a timestamp)"}
    dir_name = name
    src = _universal_dir() / dir_name
    if not src.is_dir():
        return {"ok": False, "error": f"Backup '{dir_name}' not found"}
    zip_path = _universal_dir() / f"{dir_name}.zip"
    tmp_path = _universal_dir() / f".{dir_name}.zip.partial"
    try:
        tmp_path.unlink(missing_ok=True)
        # The vault and its key in one file: readable by this account only
        # from its first byte, then renamed into place (a rename keeps it).
        _create_private_archive(tmp_path)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file in src.rglob("*"):
                if file.is_file():
                    zf.write(file, file.relative_to(src.parent))
        tmp_path.replace(zip_path)
        size_mb = round(zip_path.stat().st_size / (1024 * 1024), 1)
        logger.info("[universal-backup] archived %s → %s (%.1f MB)", dir_name, zip_path.name, size_mb)
        return {"ok": True, "archive": str(zip_path), "size_mb": size_mb}
    except Exception as exc:
        from kazma_core.errors import described_error

        try:
            tmp_path.unlink(missing_ok=True)  # never a half-written archive left
        except OSError:
            pass
        return {"ok": False, "error": described_error("the archive could not be written", exc)}
