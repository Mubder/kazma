"""Bundle importer — restore a bundle into THIS machine (invariant C atomicity).

Entry point: :func:`import_bundle`. Orchestrates:

  1. **verify** the bundle (structure, hashes, manifest compat).
  2. **vault-key pairing** (invariant A) — MATCH/EMPTY proceed; MISMATCH
     aborts unless ``reset_vault_key=True``.
  3. **stage** everything to ``kazma-data/.migrate-staging-<ts>/`` (never
     touch live DBs mid-import).
  4. **path translation** (invariant B) — rewrite embedded source paths to
     the target root in the staged databases' columns named by
     ``_PATH_REWRITE_TARGETS`` (workspaces.root_path, chat history, memory,
     cron prompts, artifacts, task ledgers). config.yaml is imported as
     exported.
  5. **backup** the existing live DBs to ``.migrate-backup-<ts>/`` (WAL-safe).
  6. **preflight** Postgres-bundle vs SQLite-target (abort before live writes).
     Then **pg_restore** (if dump present), then **swap** SQLite atomically.
  7. **files** — the data dir's other entries (``assets/``), each asked
     ``store_registry.carried_in_bundle`` again; a file the target had and
     the bundle replaces is kept in ``.migrate-backup-<ts>/files/``.
  8. **report** — row counts changed, warnings, the backup path to roll back.

Any exception before the SQLite swap leaves live SQLite untouched; a failed
swap rolls ``.migrate-backup-<ts>`` back. Staging is preserved on failure.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazma_core.errors import described_error
from kazma_core.language_lock import operator_message
from kazma_core.migration.bundle import (
    IN_USE_MARKER,
    STALE_STAGING_S,
    KazmaBundle,
    mark_working_folder,
    parse_meta_env,
    release_working_folder,
    sweep_working_folders,
)
from kazma_core.migration.exporter import _DATA_DIR_DBS as _EXPORTED_DATA_DIR_DBS
from kazma_core.migration.path_rewrite import build_path_map, rewrite_paths_in_sqlite
from kazma_core.migration.vault_pairing import VaultKeyStatus, _set_env_key, check_vault_key, sync_vault_key

logger = logging.getLogger(__name__)

__all__ = ["ImportReport", "import_bundle"]

# (bundle_db_name, [(table, text_column), ...]) — columns that may hold
# embedded absolute paths and need rewriting on import.
_PATH_REWRITE_TARGETS: list[tuple[str, list[tuple[str, str]]]] = [
    # workspaces.db — the workspace root_path pointer (rewritten first; merged
    # into settings.db after the swap).
    ("workspaces.db", [("workspaces", "root_path")]),
    # snapshots.db is not carried (store_registry, Time Travel audit TT-05);
    # an older bundle's copy is not restored.
    # chat history — tool results / file refs inside the messages JSON.
    ("chat_sessions.db", [("sessions", "messages")]),
    ("chat_sessions_spool.db", [("spool", "payload")]),
    # memory_state.db — entities/episodes/beliefs may cite source files.
    ("memory_state.db", [
        ("entities", "metadata_json"),
        ("episodes", "user_text"),
        ("episodes", "assistant_text"),
        ("episodes", "summary_text"),
        ("episodes", "metadata_json"),
        ("beliefs", "object"),
        ("beliefs", "metadata_json"),
        ("procedural_dags", "preconditions_json"),
        ("procedural_dags", "dag_steps_json"),
        ("procedural_dags", "postconditions_json"),
    ]),
    # memory_ops.db — audit/task queue references.
    ("memory_ops.db", [
        ("memory_audit_log", "reason"),
        ("memory_audit_log", "state_before_json"),
        ("memory_audit_log", "state_after_json"),
    ]),
    # cron.db — prompt text may reference file paths.
    ("cron.db", [("cron_jobs", "prompt")]),
    # agent_artifacts.db — scratchpad findings and drafts can cite files.
    ("agent_artifacts.db", [("agent_artifacts", "value")]),
    # task_ledgers.db — goals, steps and findings name files being worked on.
    ("task_ledgers.db", [
        ("task_ledgers", "goal"),
        ("task_ledgers", "next_action"),
        ("task_ledgers", "steps"),
        ("task_ledgers", "findings"),
    ]),
]

# The SQLite data files the bundle may contain, mapped to their destination
# resolver. Any file present in the bundle is restored (swapped onto live);
# absent files are skipped.
#
# NOTE: ``settings.db`` is intentionally ABSENT from this map. A bundle in
# the older layout carries a KB-only ``settings.db`` (the Knowledge Library
# moved to its own ``knowledge.db`` on 2026-10-14, KB-E10). It must NEVER be
# swapped onto the live settings.db (that would clobber the target's config
# + the already-merged workspaces table): ``_stage_legacy_knowledge`` builds
# ``knowledge.db`` from it in staging, through the store's own schema.
#
# The plain data_dir joins come from the exporter's list, which comes from
# ``kazma_core.store_registry`` — one list, so a store the exporter carries
# is a store the importer restores. (Both used to be hand-kept, and both
# lacked agent_artifacts.db, x_scheduled.db, hitl_gates.db and five more.)
_BUNDLE_DB_TO_DEST_RESOLVER: dict[str, str | None] = {
    "memory_state.db": "primary_memory_db",
    "memory_ops.db": "memory_ops_db",
    "swarm_tasks.db": "swarm_tasks_db",
    "checkpoints.db": "checkpoints_db",
    "knowledge_graph.db": "knowledge_graph_db",
    "vault.db": "vault_db_path",
    **{name: None for name in _EXPORTED_DATA_DIR_DBS},  # plain data_dir join
}


def _dest_map_for(staged_data: Path) -> dict[str, str | None]:
    """The static map plus declared families present in this bundle.

    Family members (``checkpoints_<tenant>.db``) are named at runtime, so
    the bundle — not a list — says which exist.
    """
    from kazma_core.store_registry import bundle_family_patterns

    dest = dict(_BUNDLE_DB_TO_DEST_RESOLVER)
    for pattern in bundle_family_patterns():
        for staged in staged_data.glob(pattern):
            dest.setdefault(staged.name, None)
    return dest


@dataclass
class ImportReport:
    """Result of :func:`import_bundle`."""

    ok: bool = False
    dry_run: bool = False
    bundle_path: str = ""
    target_data_dir: str = ""
    target_workspace_root: str = ""
    backup_path: str = ""
    staging_path: str = ""
    vault_status: str = ""
    vault_message: str = ""
    files_restored: list[str] = field(default_factory=list)
    rows_rewritten: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def _live_server_detected() -> tuple[bool, str]:
    """Detect a running Kazma server before swapping live DBs (audit M-P6).

    Primary signal: a fresh ``system.heartbeat.epoch`` in ConfigStore (the
    app stamps it every 60s; <120s old = live process sharing THIS data
    dir — exactly the process whose WAL frames a swap would discard).

    Optional signal (``KAZMA_MIGRATE_CHECK_PORT=1``): something listening
    on KAZMA_PORT/PORT (default 9090). Off by default because port probes
    are environment-wide (a dev server on 9090 would block imports of
    unrelated test data dirs).

    Returns ``(detected, why)``.
    """
    try:
        from kazma_core.config_store import get_config_store

        hb = get_config_store().get("system.heartbeat.epoch", None)
        if hb is not None:
            try:
                import time as _time

                if _time.time() - float(hb) < 120:
                    return True, "fresh heartbeat (system.heartbeat.epoch <120s old)"
            except (TypeError, ValueError):
                pass
    except Exception:
        pass
    import os as _os

    if (_os.environ.get("KAZMA_MIGRATE_CHECK_PORT") or "").strip().lower() in (
        "1", "true", "on", "yes",
    ):
        import socket as _socket

        try:
            from kazma_core.server_port import server_port

            port = server_port()
            with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return True, f"a process is listening on 127.0.0.1:{port}"
        except Exception:
            pass
    return False, ""


def _guard_restored_x(swapped: list[str], report: ImportReport, *, settings_whole: bool = False) -> bool:
    # Restoring a publishing database never restores unattended authority.
    # Nor does a Postgres dump, which brings every settings row back whole:
    # X's account binding and an owner override of its qualification with them.
    if settings_whole or any(name in swapped for name in ("x_publications.db", "x_scheduled.db", "x_replies.db")):
        try:
            from kazma_core.x_api.restore import pause_restored_publishing

            pause_restored_publishing()
            report.warn("X publishing is paused after restore. Verify the connected account and resume in X Studio; old queues remain held.")
        except Exception as exc:
            report.error(f"X publishing restore guard failed: {exc}")
            return False

    return True


def import_bundle(
    bundle_path: str | Path,
    *,
    target_workspace_root: str | None = None,
    reset_vault_key: bool = False,
    dry_run: bool = False,
    force: bool = False,
    progress: Callable[[str], None] | None = None,
    server_stopped: bool = False,
) -> ImportReport:
    """Import a migration bundle into the current installation.

    Args:
        bundle_path: path to the .zip bundle.
        target_workspace_root: the absolute path on THIS machine that the
            source workspace root should be translated to. If None, the
            current working directory is used.
        reset_vault_key: if True and the bundle's vault key differs from the
            target's, overwrite the target ``.env`` ``KAZMA_VAULT_KEY`` (after
            backing up the existing target vault.db). Required to unblock a
            MISMATCH; default False = safe abort.
        dry_run: verify + plan only; do NOT write, swap, or rewrite anything.
        progress: optional callback for human-readable step messages.
        server_stopped: the caller holds the server stopped through its
            guard (``kazma migrate import`` does). The heartbeat a server
            stamped in the minute before it stopped is then no live server:
            the gate refused the owner's import for two minutes after the
            hold (2026-11-19).

    Returns:
        An :class:`ImportReport`. Check ``report.ok``.
    """
    # The staging folder this run marks as its own, taken off whatever way
    # the run ends: a mark left on would keep a failed import's folder from
    # ever expiring while the process that ran it lives on.
    report = ImportReport(
        dry_run=dry_run,
        bundle_path=str(bundle_path),
        target_workspace_root=target_workspace_root or str(Path.cwd()),
    )
    held: list[Path] = []
    try:
        with ExitStack() as rollback:
            report = _import_bundle(
                bundle_path, report=report,
                reset_vault_key=reset_vault_key, dry_run=dry_run, force=force,
                progress=progress, held=held, server_stopped=server_stopped, rollback=rollback,
            )
            if report.ok:
                rollback.pop_all()
            return report
    except Exception as exc:
        if not report.backup_path:
            raise
        # Late exceptions have already unwound the stack. Preserve any
        # recovery errors instead of replacing them with the original fault.
        report.ok = False
        report.error(described_error(
            operator_message("settings.migrate.failed_with_backup", path=report.backup_path), exc
        ))
        return report
    finally:
        for folder in held:
            release_working_folder(folder)


def _import_bundle(
    bundle_path: str | Path,
    *,
    report: ImportReport,
    reset_vault_key: bool,
    dry_run: bool,
    force: bool,
    progress: Callable[[str], None] | None,
    held: list[Path],
    rollback: ExitStack,
    server_stopped: bool = False,
) -> ImportReport:
    _log = lambda msg: (logger.info("[migrate:import] %s", msg), progress(msg) if progress else None)  # noqa: E731

    from kazma_core import paths

    bundle = KazmaBundle(bundle_path)
    data_dir = paths.data_dir()
    report.target_data_dir = str(data_dir)

    # ── 0. Live-server gate (audit M-P6) ───────────────────────────────
    # Swapping DB files under a live process discards WAL frames and fails
    # on Windows (os.replace over open handles). Detect a running server
    # and abort unless the operator explicitly passes force.
    if not dry_run and not server_stopped:
        live, why = _live_server_detected()
        if live and not force:
            report.error(
                f"Refusing import: a live Kazma server was detected ({why}). "
                "Stop the server (or kazma_guard) first, or pass --force to "
                "proceed at your own risk — uncheckpointed WAL frames will "
                "be discarded."
            )
            return report
        if live and force:
            report.warnings.append(
                f"Live server detected ({why}) — proceeding anyway (--force); "
                "uncheckpointed WAL frames may be discarded."
            )

    # ── 1. Verify ──────────────────────────────────────────────────────
    _log("Verifying bundle integrity…")
    verify = bundle.verify()
    if not verify.ok:
        report.errors.extend(verify.errors)
        return report
    report.warnings.extend(verify.warnings)
    _log(f"  OK — {verify.file_count} files, {verify.total_bytes // 1024} KB")

    # ── 2. Vault-key pairing (invariant A) ─────────────────────────────
    _log("Checking vault-key pairing…")
    meta = parse_meta_env(bundle.read_text("meta.env"))
    bundle_key = meta.get("KAZMA_VAULT_KEY", "")
    pairing = check_vault_key(
        bundle_vault_key=bundle_key,
        bundle_has_vault_db=bundle.has_file("data/vault.db"),
        bundle_fingerprint=bundle.manifest.vault_key_fingerprint,
    )
    report.vault_status = pairing.status.value
    report.vault_message = pairing.message
    _log(f"  vault status: {pairing.status.value}")

    # Internal inconsistency (tampered meta.env) is a HARD abort that
    # --reset-vault-key MUST NOT bypass — otherwise an attacker-crafted bundle
    # whose meta.env key disagrees with its manifest fingerprint could
    # overwrite the target's legitimate KAZMA_VAULT_KEY via sync_vault_key
    # and swap in the attacker's vault.db. (audit finding)
    if pairing.status == VaultKeyStatus.INCONSISTENT:
        report.error(pairing.message)
        report.error(
            "Refusing import: bundle is internally inconsistent. "
            "--reset-vault-key cannot override a tamper signal."
        )
        return report

    if pairing.status == VaultKeyStatus.MISMATCH and not reset_vault_key:
        report.error(pairing.message)
        report.warn("Re-run with --reset-vault-key to overwrite the target's key.")
        return report
    if pairing.status == VaultKeyStatus.MISMATCH and reset_vault_key:
        _log("  --reset-vault-key: will overwrite target KAZMA_VAULT_KEY after backup")

    # ── 2b. Where the document list goes: decided before anything changes.
    docs_to_sqlite, docs_refusal = _document_list_plan(bundle, data_dir)
    if docs_refusal:
        report.error(docs_refusal)
        return report
    if docs_to_sqlite:
        _log(f"  document list: {_DOCS_SQLITE_NOTE}")

    if dry_run:
        _log("DRY RUN — no changes will be made. Plan below.")
        _plan_path_rewrite(bundle, report, _log)
        report.ok = True
        return report

    # ── 3. Stage ───────────────────────────────────────────────────────
    ts = int(time.time())
    staging = data_dir / f".migrate-staging-{ts}"
    report.staging_path = str(staging)
    # Earlier staging folders lose their meta.env. A failed import keeps its
    # staging so the operator can take the files it could not restore; one
    # older than STALE_STAGING_S (30 days) is removed, never one a running
    # import marks as its own (2026-11-11: they were kept forever).
    sweep_working_folders(data_dir, ".migrate-staging-", max_age_s=STALE_STAGING_S)
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    mark_working_folder(staging)
    held.append(staging)
    _log(f"Extracting bundle to staging ({staging.name})…")
    # meta.env stays in the bundle: it was read from there above, and a
    # staging folder kept on failure must not hold the vault key in clear.
    # A bundle cannot plant the in-use mark either.
    bundle.extract_all(staging, exclude=("meta.env", IN_USE_MARKER))

    # ── 4. Path translation (invariant B) ──────────────────────────────
    _apply_path_rewrite(staging, bundle, report.target_workspace_root, report, _log)

    # ── 5. Vault-key sync: checked now, written after the swap ─────────
    # The key is written only once the bundle's databases are in place
    # (_sync_vault_after_swap), and put back on every later rollback (audit
    # 2026-10-26 AUD-004). Written here, before the preflight below, an
    # import that then stopped ("the target backend is SQLite", "Live SQLite
    # files were not modified") left the target with the bundle's key and
    # its own vault.db moved aside: every secret unreadable at the next boot.
    env_path: Path | None = None
    if pairing.status in (VaultKeyStatus.MISMATCH, VaultKeyStatus.EMPTY) and bundle_key:
        # find the .env (project root, one level up from data_dir).
        env_path = _find_env_file(data_dir)
        if env_path is None:
            # No .env to persist KAZMA_VAULT_KEY into. If we continued, the
            # bundle's vault.db would be swapped in (step 6) but its matching
            # key would be written NOWHERE → every encrypted secret becomes
            # undecryptable on next boot (the #1 silent-breakage mode invariant
            # A exists to prevent), while the import still reported ok=True.
            # Treat as fatal: the operator must provide a .env first.
            report.error(
                "No .env found to write KAZMA_VAULT_KEY. The bundle's vault.db "
                "cannot decrypt without its matching key — create a .env (or set "
                "KAZMA_VAULT_KEY in the environment) and re-run."
            )
            return report

    # ── 6. Preflight PG bundle, backup live DBs, pg_restore, then SQLite swap
    # (audit C-2). SQLite-target + postgres.dump used to abort AFTER live
    # SQLite files were already replaced.
    staged_data = staging / "data"
    if not _stage_legacy_knowledge(staged_data, report, _log):
        return report
    staged_pg_dump = staged_data / "postgres.dump"
    target_dsn = ""
    if staged_pg_dump.exists():
        from kazma_core.db.backend import get_database_url, is_postgres

        if not is_postgres():
            report.error(
                "bundle contains a Postgres dump but the target backend is SQLite. "
                "The Postgres tables (settings, chat sessions, checkpoints) cannot "
                "be restored into SQLite. Set KAZMA_DB_BACKEND=postgres + "
                "KAZMA_DATABASE_URL on the target and re-import. Live SQLite "
                "files were not modified."
            )
            return report
        target_dsn = get_database_url()
        if not target_dsn:
            report.error(
                "bundle has a Postgres dump and target is Postgres, but "
                "KAZMA_DATABASE_URL is not set. Set it and re-run. Live "
                "SQLite files were not modified."
            )
            return report

    backup_dir = data_dir / f".migrate-backup-{ts}"
    # A rapid retry must never overwrite the previous recovery copy.
    if backup_dir.exists():
        backup_dir = data_dir / f".migrate-backup-{time.time_ns()}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    report.backup_path = str(backup_dir)
    _log(f"Backing up live DBs to {backup_dir.name}/…")

    existed_before, failed_backup = _back_up_live_dbs(staged_data, paths, data_dir, backup_dir)
    if failed_backup:
        report.error(_backup_refusal(failed_backup, staged_data, paths, data_dir))
        return report

    if target_dsn:
        from kazma_core.db.pg_backup import _is_valid_dump
        from kazma_core.migration.pg_bridge import PG_TOOL_ERRORS, dump_database, restore_database

        # Match the exporter's whole-database dump. A scheduled, table-only
        # backup cannot undo a migration and can be pruned during the import.
        saved = backup_dir / "postgres.dump"
        try:
            written = dump_database(target_dsn, saved)
            if written != saved or not _is_valid_dump(saved):
                raise ValueError(operator_message("settings.migrate.invalid_dump"))
        except PG_TOOL_ERRORS as exc:
            report.error(described_error(
                operator_message("settings.migrate.backup_failed"), exc
            ))
            return report
        _log(operator_message("settings.migrate.backup", path=saved))
        try:
            lines = restore_database(staged_pg_dump, target_dsn, progress=_log)
        except PG_TOOL_ERRORS as exc:
            report.error(described_error(operator_message("settings.restore.failed"), exc))
            return report
        rollback.callback(_rollback_postgres, saved, target_dsn, report)
        if lines:
            report.warn(operator_message("settings.restore.diagnostics", count=lines))

    # The callbacks cover early returns and exceptions, including errors
    # after the vault and file steps. Each undo runs even if another fails.
    swapped: list[str] = []
    rollback.callback(_rollback_sqlite_swap, backup_dir, swapped, paths, data_dir, existed_before, report)
    install_failures: list[str] = []
    for arc_name, resolver_name in _dest_map_for(staged_data).items():
        src_staged = staged_data / arc_name
        if not src_staged.exists():
            continue
        dest = _dest_for_bundle_db(arc_name, resolver_name, paths, data_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        swap_tmp = dest.with_name(dest.name + ".swap-tmp")
        swap_tmp.unlink(missing_ok=True)
        if not _staged_copy(arc_name, src_staged, swap_tmp, dest, report, _log):
            install_failures.append(arc_name)
            swap_tmp.unlink(missing_ok=True)
            continue
        # After the copy above has read the file in place: its newest entries
        # (an opt-out, a forget) may still be in the log beside it.
        for suffix in ("-wal", "-shm", "-journal"):
            stale = dest.with_name(dest.name + suffix)
            stale.unlink(missing_ok=True)
        try:
            os.replace(swap_tmp, dest)
        except OSError as exc:
            report.error(f"failed to swap {arc_name} into place: {exc}")
            install_failures.append(arc_name)
            swap_tmp.unlink(missing_ok=True)
            continue
        swapped.append(arc_name)
    report.files_restored = swapped
    if install_failures:
        _log(
            f"  {len(install_failures)} DB(s) failed to install — rolling back "
            + ", ".join(install_failures)
        )
        return report
    _log(f"  restored {len(swapped)} data files")

    # The bundle's key now, with its vault.db in place, before anything below
    # reads the vault (step 5's comment).
    vault_undo: _VaultUndo | None = None
    if env_path is not None:
        _log(f"Syncing KAZMA_VAULT_KEY into {env_path.name}...")
        try:
            vault_undo = _sync_vault_after_swap(
                bundle_key, env_path, data_dir,
                bundle_has_vault_db=bundle.has_file("data/vault.db"),
            )
        except OSError as exc:
            report.error(f"could not write KAZMA_VAULT_KEY into {env_path}: {exc}")
            return report
        rollback.callback(vault_undo.restore)
        if vault_undo.moved_vault is not None:
            report.warnings.append(
                f"Existing target vault.db backed up to {vault_undo.moved_vault.name} "
                "before overwrite."
            )

    # 7. Restore the settings. Never as leaves (FA-255): config.yaml merges
    # every row into one document, and its import flattened that back one
    # row per leaf, on top of the whole rows a Postgres dump had restored --
    # so a revoked "Allow tool" grant or a signed-out session lived on in its
    # leaves (``get`` rebuilds a missing row from its children).
    _restore_settings(staging, bundle, report, _log)

    if not _guard_restored_x(swapped, report, settings_whole=bundle.has_file("data/postgres.dump")):
        _log("  X restore guard failed — rolling back installed SQLite files")
        return report

    # 7b. Merge the standalone workspaces table (from the bundle's
    # workspaces.db) into the restored settings.db, where WorkspaceStore
    # actually reads it. The exporter emits workspaces as a dedicated file
    # for path-rewrite clarity; here we ATTACH it and copy the (already
    # path-translated) rows into settings.db, replacing any prior rows.
    # NOTE: runs AFTER the swap, so settings.db is at its LIVE location;
    # workspaces.db is still in staging (not in the swap map).
    staged_workspaces = staged_data / "workspaces.db"
    if staged_workspaces.exists():
        _log("Merging workspaces table into settings.db…")
        try:
            from kazma_core import paths as _paths

            live_settings = _paths.settings_db()
            _merge_workspaces_into_settings(live_settings, str(staged_workspaces))
        except Exception as exc:
            report.warn(f"workspaces merge failed: {exc}")

    # 7c. The Knowledge Library travels as its own store, knowledge.db, and
    # was installed with the other databases in step 6 -- staged, verified and
    # swapped like them (Knowledge audit KB-E01/KB-E10). A bundle in the older layout
    # had it staged into knowledge.db through the store's own schema in
    # step 6 (``_stage_legacy_knowledge``). The merge that ran here wrote the
    # live settings.db AFTER the swap, from importer-local DDL whose columns
    # the store does not have: it failed, and on a fresh target it left
    # tables every later KnowledgeStore() refused to open.

    # 8. Restore the data dir's other entries (assets/), verbatim. Each is
    #    asked again whether a bundle carries it, so a bundle cannot plant
    #    an install identity or a database; a file it replaces is kept in
    #    the pre-import backup. Only folders were restored before, so the
    #    swarm's worker registry could not have come back even if exported.
    file_failures = _restore_data_dir_files(
        staging / "assets", data_dir, backup_dir / "files", report, _log
    )

    # 8b. Restore the document store — documents.db + the content-addressed
    # tree — into the target's document-store root (resolved AFTER config
    # import so a custom storage_root is honored). documents.db carries no
    # embedded paths, so it needs no rewrite. A bundle whose list is a SQLite
    # file takes this install's list there too, first (step 2b).
    file_failures += _restore_documents_step(staging, staged_data, data_dir, docs_to_sqlite, report, _log)

    # 9. Notify workspace root change so MCP rebinds (AGENTS.md §10A).
    if report.target_workspace_root:
        try:
            from kazma_core.workspace.binding import notify_root_changed

            notify_root_changed(report.target_workspace_root, reason="migrate.import")
        except Exception as exc:
            logger.debug("[migrate:import] notify_root_changed failed: %s", exc)

    # Clean up staging on success. A file that could not be restored is still
    # there, and the operator needs it.
    if file_failures or report.errors:
        _log(f"  the files that could not be restored stay in {staging}")
        return report
    shutil.rmtree(staging, ignore_errors=True)
    report.ok = True
    if vault_undo is not None:
        _say_key_written(report, pairing.status)
    _log("Import complete.")
    if report.backup_path:
        _log(f"  pre-import backup: {report.backup_path}")
    return report


#: The settings rows, whole, as the exporter wrote them (FA-255).
_SETTINGS_ROWS = "settings_rows.json"

#: Never carried to another install, whatever their class: a browser's
#: sign-in belongs to the browser and the machine it signed in to.
_NEVER_CARRIED = ("web_session.",)


def _carried_in_migration(key: str) -> bool:
    """Whether a settings row travels in a migration (FA-255).

    ``settings_restore``'s classes decide, as they decide a Settings restore:
    a setting and what Kazma learned travel; the install's own credentials
    travel too (the owner's account, the platform users, the sign-in secret,
    MCP sign-ins: a moved install keeps its identity, which a Settings
    restore on the same install never needs to bring back); runtime state --
    standing approvals, folder grants, long-task records, the acquisition
    journals, boot stamps -- and browser sessions never do.
    """
    from kazma_core.settings_restore import RUNTIME, classify

    if key.startswith(_NEVER_CARRIED):
        return False
    return classify(key) != RUNTIME


def _restore_settings(staging: Path, bundle: Any, report: ImportReport,
                      log: Callable[[str], object]) -> None:
    """Write the bundle's settings into the target store, by class, whole.

    A bundle with a Postgres dump had its settings restored as whole rows by
    ``pg_restore``: nothing is written over them. Otherwise the rows the
    exporter wrote (``settings_rows.json``) are written whole, each the
    store's own row; an older bundle has only ``config.yaml``, imported
    without the rows that must not travel.
    """
    if bundle.has_file("data/postgres.dump"):
        log("Settings came with the Postgres dump, whole; config.yaml is not imported over them.")
        return
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_validation import import_leaves, validate_import_rows

    def refused(key: str) -> None:
        report.error(f"Settings import refused {key!r}. The previous value was kept.")

    rows_path = staging / _SETTINGS_ROWS
    try:
        if rows_path.exists():
            import json

            rows = json.loads(rows_path.read_text(encoding="utf-8"))
            items = [(str(r["key"]), r["value"], str(r.get("category") or "general"))
                     for r in rows if isinstance(r, dict) and _carried_in_migration(str(r.get("key", "")))]
            n = get_config_store().batch_set(validate_import_rows(items, refused))
            left = len(rows) - len(items)
            log(f"  restored {n} settings row(s); {left} row(s) of runtime state and sessions stayed behind")
            return
        config_path = staging / "config.yaml"
        if config_path.exists():
            import yaml

            log("Importing config.yaml (an older bundle) into ConfigStore…")
            try:
                data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                raise ValueError(f"config.yaml is not readable YAML: {exc}") from exc
            items = [row for row in import_leaves(data) if _carried_in_migration(row[0])]
            n = get_config_store().batch_set(validate_import_rows(items, refused))
            log(f"  imported {n} config keys")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        # An error, not a warning: the target would run without the source's
        # settings, and the report said the import worked.
        report.error(f"settings import failed: {exc}")


def _restore_data_dir_files(
    src_root: Path,
    data_dir: Path,
    backup_root: Path,
    report: ImportReport,
    log: Callable[[str], object],
) -> list[str]:
    """Put the bundle's data-dir entries (``assets/``) into *data_dir*.

    Folders merge into the target's. A file replaces the target's copy only
    when the two differ, and the target's copy is first kept under
    *backup_root*, inside the pre-import backup, so an import loses nothing
    of the target's. An entry this install keeps for itself -- its identity,
    its backups, a database -- is refused: every name the bundle holds is
    asked :func:`carried_in_bundle` again, the exporter's question. Returns
    what could not be restored.
    """
    import filecmp

    from kazma_core.store_registry import carried_in_bundle

    if not src_root.is_dir():
        return []
    failures: list[str] = []
    replaced = 0
    try:
        items = sorted(src_root.iterdir())
    except OSError as exc:
        items = []
        failures.append(f"assets/ ({exc.strerror or exc})")
    for item in items:
        label = item.name + ("/" if item.is_dir() else "")
        if item.is_symlink() or not carried_in_bundle(item.name):
            report.warn(f"not restored: {label} (this install keeps its own)")
            continue
        try:
            sources = [item] if item.is_file() else sorted(
                p for p in item.rglob("*") if p.is_file() and not p.is_symlink()
            )
        except OSError as exc:
            failures.append(f"{label} ({exc.strerror or exc})")
            continue
        for src in sources:
            rel = src.relative_to(src_root)
            dest = data_dir / rel
            try:
                if dest.exists() and not dest.is_file():
                    failures.append(f"{rel.as_posix()} (a folder of that name is here)")
                    continue
                if dest.is_file():
                    if filecmp.cmp(src, dest, shallow=False):
                        continue
                    keep = backup_root / rel
                    keep.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, keep)
                    replaced += 1
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            except OSError as exc:
                failures.append(f"{rel.as_posix()} ({exc.strerror or exc})")
        report.files_restored.append(label)
        log(f"  restored {label}")
    if replaced:
        log(f"  {replaced} file(s) this install had are kept in {backup_root}")
    if failures:
        report.error(
            f"{len(failures)} file(s) could not be restored: " + ", ".join(failures[:10])
        )
    return failures


def _staged_copy(arc_name: str, src_staged: Path, swap_tmp: Path, dest: Path, report: ImportReport,
                 log: Callable[[str], object]) -> bool:
    """The bundle's copy of *arc_name* written beside its place (*swap_tmp*),
    keeping what the copy in place holds beyond it (:func:`_keep_newer_copy`);
    False, said in *report*, when either step failed (the caller rolls back)."""
    from kazma_core.memory.backup import _backup_one

    if not _backup_one(src_staged, swap_tmp):
        report.error(f"failed to install {arc_name} (online backup failed)")
        return False
    return _keep_newer_copy(arc_name, swap_tmp, dest, report, log)


def _keep_newer_copy(arc_name: str, incoming: Path, dest: Path, report: ImportReport,
                     log: Callable[[str], object]) -> bool:
    """Before the bundle's copy of a store an older copy never takes back
    (``store_registry.newer_kept_stores``: the forget journal) replaces the
    one in place, keep in it what the one in place holds beyond it
    (``backup.newer_kept``, 2026-12): a bundle made before a forget brought
    the journal back without it, and the forgotten turns returned with the
    bundle's memory, with nothing said. False when it could not be kept: the
    import installs nothing then (the caller rolls back)."""
    from kazma_core.backup.newer_kept import KEEP_ERRORS, DamagedCopy, keep_newer
    from kazma_core.store_registry import newer_kept_stores

    if arc_name not in newer_kept_stores():
        return True
    try:
        kept = keep_newer(arc_name, incoming, dest)
    except DamagedCopy as exc:
        report.error(str(exc))
        return False
    except KEEP_ERRORS as exc:  # said, and the import stops
        report.error(f"could not keep this install's later entries in the bundle's {arc_name} "
                     f"({type(exc).__name__}); nothing was changed")
        return False
    if kept:
        message = (f"{kept} entr{'y' if kept == 1 else 'ies'} of this install's {arc_name} newer than the "
                   "bundle kept: the forgets made here since the bundle are applied to its memory when "
                   "Kazma starts")
        if arc_name == "x_replies.db":
            message = f"Kept {kept} later X recipient protections from this install."
        report.warn(message)
        log(f"  {message}")
    return True


def _backup_refusal(arc_name: str, staged_data: Path, paths: Any, data_dir: Path) -> str:
    """Why the copy in place of *arc_name* was not saved, and what to do."""
    from kazma_core.backup.newer_kept import damaged_advice

    dest = _dest_for_bundle_db(arc_name, _dest_map_for(staged_data)[arc_name], paths, data_dir)
    return damaged_advice(arc_name, dest) or (
        f"could not back up the live {arc_name} before replacing it; "
        "nothing was changed. Free disk space or stop the server, "
        "and re-run."
    )


def _dest_for_bundle_db(
    arc_name: str,
    resolver_name: str | None,
    paths: Any,
    data_dir: Path,
) -> Path:
    if resolver_name:
        return Path(getattr(paths, resolver_name)())
    return data_dir / arc_name


def _back_up_live_dbs(
    staged_data: Path, paths: Any, data_dir: Path, backup_dir: Path,
) -> tuple[set[str], str]:
    """Copy every live database the swap will replace into *backup_dir*.

    Returns the names that existed before the swap, and the first whose copy
    failed ("" when all were copied). The copy must exist before anything
    changes (audit 2026-10-26 AUD-003): its result was ignored, so a failed
    copy (a full disk, a locked file under --force) went on to the swap, and
    the rollback -- seeing no backup -- took the file for one that had not
    existed and deleted it.
    """
    from kazma_core.memory.backup import _backup_one

    existed: set[str] = set()
    for arc_name, resolver_name in _dest_map_for(staged_data).items():
        if not (staged_data / arc_name).exists():
            continue
        dest = _dest_for_bundle_db(arc_name, resolver_name, paths, data_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            existed.add(arc_name)
            if not _backup_one(dest, backup_dir / arc_name):
                return existed, arc_name
    return existed, ""


class _VaultUndo:
    """What the vault-key sync changed, and how to put it back."""

    def __init__(self, env_path: Path, env_before: str | None,
                 environ_before: str | None, moved_vault: Path | None,
                 vault_path: Path) -> None:
        self.env_path = env_path
        self.env_before = env_before
        self.environ_before = environ_before
        self.moved_vault = moved_vault
        self.vault_path = vault_path

    def restore(self) -> None:
        try:
            if self.env_before is None:
                self.env_path.unlink(missing_ok=True)
            else:
                # The one env-file writer: restricted before the old key is
                # back in it (a plain write left it readable by Users).
                from kazma_core.env_files import write_env_text

                write_env_text(self.env_path, self.env_before)
        except OSError:
            logger.error("[migrate:import] could not restore %s", self.env_path, exc_info=True)
        if self.environ_before is None:
            os.environ.pop("KAZMA_VAULT_KEY", None)
        else:
            os.environ["KAZMA_VAULT_KEY"] = self.environ_before
        if self.moved_vault is not None and self.moved_vault.exists():
            try:
                os.replace(self.moved_vault, self.vault_path)
            except OSError:
                logger.error("[migrate:import] could not put back %s", self.vault_path,
                             exc_info=True)


def _sync_vault_after_swap(bundle_key: str, env_path: Path, data_dir: Path, *,
                           bundle_has_vault_db: bool) -> _VaultUndo:
    """Write the bundle's key; return what to undo if a later step rolls back.

    When the bundle carried a vault.db, the swap already put it in place (the
    target's own copy is in the pre-swap backup), so it must not be moved
    aside here. Without one, the target's vault.db -- encrypted with a key
    that is about to be replaced -- is moved aside as before.
    """
    env_before = env_path.read_text(encoding="utf-8") if env_path.exists() else None
    environ_before = os.environ.get("KAZMA_VAULT_KEY")
    moved = sync_vault_key(
        bundle_vault_key=bundle_key,
        env_path=env_path,
        target_data_dir=data_dir,
        move_existing_vault=not bundle_has_vault_db,
    )
    return _VaultUndo(env_path, env_before, environ_before, moved, data_dir / "vault.db")


def _rollback_postgres(saved: Path, dsn: str, report: ImportReport) -> None:
    from kazma_core.migration.pg_bridge import PG_TOOL_ERRORS, restore_database

    try:
        lines = restore_database(saved, dsn)
    except PG_TOOL_ERRORS as exc:
        report.error(described_error(
            operator_message("settings.migrate.rollback_failed", path=saved),
            exc,
        ))
    else:
        report.warn(operator_message("settings.migrate.rolled_back"))
        if lines:
            report.warn(operator_message("settings.restore.diagnostics", count=lines))


def _rollback_sqlite_swap(
    backup_dir: Path,
    swapped: list[str],
    paths: Any,
    data_dir: Path,
    existed_before: set[str],
    report: ImportReport | None = None,
) -> None:
    """Restore live SQLite files from the pre-swap backup (audit C-2).

    A file is deleted only when it did not exist before the swap
    (``existed_before``), never because its backup is missing (AUD-003).
    """
    from kazma_core.memory.backup import _backup_one

    if report is not None:
        report.files_restored = []
    for arc_name in swapped:
        resolver_name = _BUNDLE_DB_TO_DEST_RESOLVER.get(arc_name)
        dest = _dest_for_bundle_db(arc_name, resolver_name, paths, data_dir)
        bak = backup_dir / arc_name
        if bak.exists():
            if not _backup_one(bak, dest):
                if report is not None:
                    report.error(operator_message("settings.migrate.sqlite_failed", path=bak))
                logger.error(
                    "[migrate:import] rollback of %s failed; its pre-import copy "
                    "is %s", arc_name, bak,
                )
            continue
        if arc_name in existed_before:
            if report is not None:
                report.error(operator_message("settings.migrate.missing_copy", path=bak))
            logger.error(
                "[migrate:import] no pre-import copy of %s to roll back to; the "
                "imported file is left in place", arc_name,
            )
            continue
        # File did not exist live before the swap — drop the new one.
        try:
            dest.unlink(missing_ok=True)
        except OSError as exc:
            problem = described_error(operator_message("settings.migrate.remove_failed", path=dest), exc)
            if report is not None:
                report.error(problem)


# ── Path-rewrite orchestration ────────────────────────────────────────────


def _plan_path_rewrite(
    bundle: KazmaBundle, report: ImportReport, _log: Callable[[str], None]
) -> None:
    """Dry-run: report what path translation WOULD do, write nothing."""
    src_root = bundle.manifest.source_workspace_root
    if not src_root or src_root == report.target_workspace_root:
        _log("  no path translation needed (same root or none detected)")
        return
    _log(f"  would rewrite {src_root} -> {report.target_workspace_root}")
    for db_name, cols in _PATH_REWRITE_TARGETS:
        if bundle.has_file(f"data/{db_name}"):
            col_list = ", ".join(f"{t}.{c}" for t, c in cols)
            _log(f"    {db_name}: {col_list}")


def _apply_path_rewrite(
    staging: Path,
    bundle: KazmaBundle,
    target_root: str,
    report: ImportReport,
    _log: Callable[[str], None],
) -> None:
    """Rewrite embedded paths in the staged data DBs (invariant B)."""
    src_root = bundle.manifest.source_workspace_root
    src_data_dir = bundle.manifest.source_data_dir
    if not src_root:
        _log("  no source workspace root recorded — skipping path rewrite")
        return
    if src_root == target_root and (not src_data_dir or src_data_dir == str(staging.parent)):
        _log("  source root == target root — skipping path rewrite")
        return

    path_map = build_path_map(src_root, target_root, source_data_dir=src_data_dir, target_data_dir=str(staging.parent))
    if path_map.is_empty():
        return

    _log(f"  rewriting paths: {src_root} -> {target_root}")
    staged_data = staging / "data"
    for db_name, cols in _PATH_REWRITE_TARGETS:
        db_file = staged_data / db_name
        if not db_file.exists():
            continue
        _log(f"    {db_name}: {len(cols)} column(s)…")

        def _prog(done: int, total: int) -> None:
            if total and done % 500 == 0:
                _log(f"      {db_name}: {done}/{total} rows")

        try:
            changed = rewrite_paths_in_sqlite(str(db_file), cols, path_map, progress=_prog)
            if changed:
                report.rows_rewritten[db_name] = changed
        except Exception as exc:
            report.warn(f"path rewrite failed for {db_name}: {exc}")


#: What the import says, and writes, when a bundle's document list is a
#: SQLite file and this install would keep its list on Postgres.
_DOCS_SQLITE_NOTE = (
    "the bundle's document list is a SQLite file (as the source kept it): "
    "KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite is written into .env so this "
    "install keeps it there too"
)


def _document_list_plan(bundle: Any, data_dir: Path) -> tuple[bool, str]:
    """``(set_sqlite, refusal)`` for the bundle's document list.

    A bundle carries ``data/documents.db`` only when its source kept the
    list in SQLite (its Postgres dump holds the rest). The import installs it
    only where this install's list is SQLite too (``_restore_document_store``),
    and on an install whose list follows Postgres (the default with a Postgres
    database) it said one line, "documents.db not installed", and the owner's
    29 documents were contents with no list (2026-11-19). Now: the setting
    unset or ``auto``, the import writes ``sqlite`` (``set_sqlite``); named
    ``postgres``, the import stops before anything changes (``refusal``): a
    list cannot be poured from one into the other here.
    """
    if not bundle.has_file("data/documents.db"):
        return False, ""
    from kazma_core.documents.backup import installed_document_backends

    metadata, _jobs = installed_document_backends()
    if metadata != "postgres":
        return False, ""
    named = (os.environ.get("KAZMA_DOCUMENTS_METADATA_BACKEND") or "").strip().lower()
    if named not in ("", "auto"):
        return False, (
            "The bundle's document list is a SQLite file (as the source kept it), and "
            f"this install names Postgres for its list (KAZMA_DOCUMENTS_METADATA_BACKEND={named}). "
            "The import cannot move a list from one into the other: set "
            "KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite in .env (or remove the line) and run it again. "
            "Nothing was changed."
        )
    if _find_env_file(data_dir) is None:
        return False, (
            "The bundle's document list is a SQLite file, and there is no .env to say so in "
            "(KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite). Create the install's .env and run it "
            "again. Nothing was changed."
        )
    return True, ""


def _say_key_written(report: Any, status: VaultKeyStatus) -> None:
    """The vault status once the bundle's key was written and stayed: the
    pairing's "mismatch" (read before the swap) is no longer true, and
    printed at the end it told the owner to re-run with the flag they had
    used (2026-11-19)."""
    if status == VaultKeyStatus.EMPTY:
        report.vault_status = "set"
        report.vault_message = "the bundle's KAZMA_VAULT_KEY was written into .env; vault.db will decrypt"
    else:
        report.vault_status = "replaced"
        report.vault_message = (
            "this install's KAZMA_VAULT_KEY was replaced with the bundle's; vault.db will decrypt"
        )


def _restore_documents_step(staging: Path, staged_data: Path, data_dir: Path, docs_to_sqlite: bool,
                            report: Any, _log: Any) -> list[str]:
    """Step 8b: the document store, its list kept in SQLite first when the
    bundle's is (step 2b). What could not be restored, or ``[]``."""
    if docs_to_sqlite and not _keep_document_list_in_sqlite(data_dir, report, _log):
        return ["document store"]
    return _restore_documents_reported(staging, staged_data, report, _log)


def _keep_document_list_in_sqlite(data_dir: Path, report: Any, _log: Any) -> bool:
    """Write ``KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite`` (``.env`` and this
    process) before the document store is restored, so it installs the
    bundle's list. False, with the error reported, when it cannot."""
    env_path = _find_env_file(data_dir)
    if env_path is None:
        report.error("could not write KAZMA_DOCUMENTS_METADATA_BACKEND: no .env found")
        return False
    try:
        _set_env_key(env_path, "KAZMA_DOCUMENTS_METADATA_BACKEND", "sqlite")
    except OSError as exc:
        report.error(f"could not write KAZMA_DOCUMENTS_METADATA_BACKEND into {env_path}: {exc}")
        return False
    os.environ["KAZMA_DOCUMENTS_METADATA_BACKEND"] = "sqlite"
    _log(f"  {_DOCS_SQLITE_NOTE}")
    report.warn(
        "The document list stays in SQLite, as the source kept it "
        "(KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite was written into .env)."
    )
    return True


def _find_env_file(data_dir: Path) -> Path | None:
    """Locate the target project's ``.env`` for vault-key sync.

    Prefers the CWD's ``.env`` because the import is always run from the
    target install's directory — that's the authoritative .env the operator
    expects the key to land in. Falls back to ``kazma-data/``'s sibling only
    if CWD has no .env. The previous order (data_dir first) was wrong when
    Kazma was editable-installed from a DIFFERENT repo than the one being
    migrated into: ``data_dir`` resolved via the package's project root and
    pointed at the *package's* repo .env, so the synced key landed in the
    wrong file and the target's vault.db stayed undecryptable.
    """
    candidates = [
        Path.cwd() / ".env",
        data_dir.parent / ".env",
    ]
    for c in candidates:
        if c.exists():
            return c
    # Last resort: create one in the CWD so the key isn't lost.
    return None


def _restore_documents_reported(
    staging: Path, staged_data: Path, report: Any, _log: Any
) -> list[str]:
    """Restore the document store; what could not be restored (or ``[]``).

    A document store the bundle carries and the import could not put back is
    a failed import (DOC-A8, 2026-10-13): it was a warning, the import said
    ok, and the target ran with its documents' files missing.
    """
    try:
        _restore_document_store(staging, staged_data, report, _log)
    except Exception as exc:  # noqa: BLE001 - reported as the import's failure
        failure = f"document store restore failed: {exc}"
        report.error(failure)
        _log(f"  ✗ {failure}")
        return ["document store"]
    return []


def _bundle_files(tree: Path) -> list[Path]:
    """Every file under a bundle's *tree*, links not followed; raises when a
    folder of it cannot be listed (recheck 9, the failure matrix: ``rglob``
    passed over a folder it could not list, and the import said it restored
    a store that lacked that folder's originals)."""
    def unread(error: OSError) -> None:
        raise error

    found: list[Path] = []
    for folder, _dirs, names in os.walk(tree, onerror=unread):
        found.extend(Path(folder) / name for name in names)
    return sorted(found)


def _restore_document_store(
    staging: Path, staged_data: Path, report: Any, _log: Any
) -> None:
    """Restore documents.db + the content-addressed tree into the target store.

    Backs up the live documents.db first (WAL-safe), installs the staged
    snapshot, then copies the staged content tree verbatim into the target's
    ``document-store`` root. Content is content-addressed (immutable, no
    embedded paths), so the copy is idempotent and needs no rewrite.
    """
    staged_db = staged_data / "documents.db"
    staged_tree = staging / "document-store"
    if not staged_db.exists() and not staged_tree.exists():
        return
    from kazma_core.documents.backup import UNSUPPORTED_SHAPE, installed_document_backends
    from kazma_core.documents.config import get_document_storage_root
    from kazma_core.memory.backup import _backup_one

    # The target's catalog decides what goes where (DOC-A7): on Postgres it
    # came with data/postgres.dump and only the content files are put back.
    metadata, jobs = installed_document_backends()
    if metadata == "postgres" and jobs != "postgres":
        raise RuntimeError(UNSUPPORTED_SHAPE)
    target_root = Path(get_document_storage_root())
    target_root.mkdir(parents=True, exist_ok=True)

    if staged_db.exists() and metadata == "postgres":
        _log("  documents.db not installed: the target's document catalog is on Postgres")
    elif staged_db.exists():
        # Both copies answer whether they worked (audit 2026-10-26,
        # result-must-be-used gate). Both answers were dropped: a failed
        # safety copy went on to overwrite the live catalog with no backup of
        # it, and a failed install -- ``_backup_one`` removes its destination
        # when a copy fails, and the destination WAS the live file -- left
        # the target with no documents.db while the log said "restored".
        live_db = target_root / "documents.db"
        if live_db.exists():
            backup_to = (
                Path(report.backup_path) / "documents.db" if report.backup_path
                else target_root / "documents.db.pre-import"
            )
            if not _backup_one(live_db, backup_to):
                raise RuntimeError(
                    f"could not back up the live documents.db to {backup_to}; "
                    "it was left as it was"
                )
        # Copied beside the live file, then swapped in: a copy that fails
        # never touches it.
        incoming = live_db.with_name(live_db.name + ".importing")
        if not _backup_one(staged_db, incoming):
            raise RuntimeError(
                "could not copy the bundle's documents.db; the live one was left as it was"
            )
        for suffix in ("-wal", "-shm", "-journal"):
            stale = live_db.with_name(live_db.name + suffix)
            stale.unlink(missing_ok=True)
        os.replace(incoming, live_db)
        _log("  restored documents.db")

    if staged_tree.exists():
        from kazma_core.documents.backup import copy_object

        count = 0
        damaged: list[str] = []
        for src in _bundle_files(staged_tree):
            rel = src.relative_to(staged_tree)
            dst = target_root / rel
            if not dst.exists():
                # Each original and manifest is checked against its digest as
                # it is put back: a damaged one is never installed, and a copy
                # cut short never stands at its name (``copy_object``), which
                # this loop would take for whole when it is run again.
                if not copy_object(src, dst, rel.as_posix(), keep_damaged=False, roots=(staged_tree, target_root))[1]:
                    damaged.append(rel.as_posix())
                    continue
                count += 1
        if damaged:
            raise RuntimeError(
                "the bundle's document file(s) do not match their digest: " + ", ".join(damaged[:3])
            )
        # A bundle from before Spaces keeps another tenant's files in the
        # root; the target's record of which tenants are in their folder
        # (documents.space_files) no longer describes them. Without it, reads
        # fall back to the root and the next start copies them again.
        from kazma_core.documents.storage import SPACE_FILES_JOURNAL

        (target_root / SPACE_FILES_JOURNAL).unlink(missing_ok=True)
        _log(f"  restored {count} document content file(s)")


def _merge_workspaces_into_settings(settings_db: str, workspaces_db: str) -> int:
    """Copy the ``workspaces`` table from a bundle's workspaces.db into settings.db.

    WorkspaceStore reads the ``workspaces`` table from settings.db (per
    stores/workspaces.py), but the exporter emits it as a standalone file for
    path-rewrite clarity. This merges the (already path-translated) rows back
    into the live settings.db, REPLACING any existing workspaces rows.

    Returns the number of rows merged. Idempotent: safe to re-run.
    """
    import sqlite3

    conn = sqlite3.connect(settings_db)
    try:
        # Ensure the workspaces table exists in settings.db (WorkspaceStore
        # creates it on init, but the restored bundle's settings.db may be
        # from before that init ran).
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS workspaces (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, root_path TEXT NOT NULL,
                created_at TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 0,
                repo_url TEXT, owner TEXT, repo TEXT, default_branch TEXT, is_github INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_workspaces_active ON workspaces(is_active);
            """
        )
        # ATTACH the bundle's workspaces.db and copy rows (delete-then-insert
        # so re-runs are idempotent).
        conn.execute("ATTACH DATABASE ? AS src", (workspaces_db,))
        try:
            conn.execute("DELETE FROM workspaces")
            cur = conn.execute(
                "INSERT INTO workspaces "
                "(id,name,root_path,created_at,is_active,repo_url,owner,repo,default_branch,is_github) "
                "SELECT id,name,root_path,created_at,is_active,repo_url,owner,repo,default_branch,is_github "
                "FROM src.workspaces"
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.execute("DETACH DATABASE src")
    finally:
        conn.close()


def _stage_legacy_knowledge(staged_data: Path, report: ImportReport, log: Callable[[str], object]) -> bool:
    """Give a bundle in the older layout its ``knowledge.db``, in staging.

    A bundle written before 2026-10-14 carried the Knowledge Library as a
    KB-only ``data/settings.db`` (the tables, copied as they were). This
    builds ``data/knowledge.db`` from it through the store's OWN schema --
    :class:`~kazma_core.stores.knowledge.KnowledgeStore` creates the tables,
    rows are copied by explicit column names and the keyword index is
    rebuilt from the chunks (Knowledge audit KB-E01) -- so it is verified,
    backed up and swapped in with the other databases. No Knowledge DDL
    lives here. A copy that fails fails the import before anything live
    changed. True to go on.
    """
    legacy = staged_data / "settings.db"
    target = staged_data / "knowledge.db"
    if not legacy.exists() or target.exists():
        return True
    try:
        from kazma_core.stores.knowledge import KnowledgeStore, copy_legacy_knowledge

        store = KnowledgeStore(db_path=str(target))
        try:
            with store._lock:  # noqa: SLF001 -- the store's own connection, once
                moved = copy_legacy_knowledge(store._get_conn(), str(legacy))  # noqa: SLF001
            if not moved:
                raise RuntimeError("the bundle's Knowledge tables could not be read")
            store.rebuild_fts(reason="migration import")
        finally:
            store.close()
    except Exception as exc:
        target.unlink(missing_ok=True)
        report.error(f"the bundle's Knowledge Library could not be staged: {exc}. "
                     "Live files were not modified.")
        return False
    log("  staged the bundle's Knowledge Library (older layout) into knowledge.db")
    return True
