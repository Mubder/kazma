"""Postgres dump/restore bridge for migration bundles (v2).

Automates the ``pg_dump`` / ``pg_restore`` round-trip that v1 left manual.
Used by the exporter (dump the source DB into the bundle) and the importer
(restore the dump into the target DB).

Design — discover the binary, don't assume an install:
- ``_resolve_pg_dump()`` / ``_resolve_pg_restore()`` try, in order:
  (1) the binary on PATH (``shutil.which``), then the one in the Postgres
      ``kazma setup postgres`` installed (its record's ``bin_dir``);
  (2) ``docker exec ${KAZMA_DB_CONTAINER:-kazma-db} <bin>`` — the robust
      default for the common Docker-based deployment, where the host has
      no local pg client tools but the DB container always does;
  (3) raise ``PgToolNotFound`` with a clear install hint if neither works.
- The DSN (``KAZMA_DATABASE_URL``) is parsed for connection params so the
  dump/restore connect to the same DB the app uses — no separate config.

Output format: custom (``-Fc``), the only format ``pg_restore`` reads.
~7× smaller than plain text and handles ``bytea`` blobs natively (the
LangGraph ``checkpoint_blobs`` table is ~834 MB of binary).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from kazma_core.docker_cli import carry_env
from kazma_core.language_lock import operator_message

logger = logging.getLogger(__name__)

__all__ = [
    "PgToolNotFound",
    "PgBridgeError",
    "PG_TOOL_ERRORS",
    "resolve_pg_dump",
    "resolve_pg_restore",
    "dump_database",
    "restore_database",
]


class PgToolNotFound(RuntimeError):
    """Raised when neither a local pg client nor a docker container is found."""


class PgBridgeError(RuntimeError):
    """Raised when pg_dump/pg_restore runs but exits non-zero.

    ``interrupted``: Kazma's own stop ended the tool
    (``kazma_core.child_stop``) -- nothing is wrong with the database.
    ``restored``: a restore's transaction committed before the failure: what
    it restored is in the database (a caller undoing it knows it is its own).
    """

    def __init__(self, message: str = "", *, interrupted: bool = False, restored: bool = False) -> None:
        super().__init__(message)
        self.interrupted = interrupted
        self.restored = restored


# Discovery, connection parsing, file I/O and the PostgreSQL utility itself.
PG_TOOL_ERRORS = (PgToolNotFound, PgBridgeError, OSError, ValueError, subprocess.SubprocessError)


@dataclass
class _DsnParts:
    """Parsed components of a Postgres DSN for pg_dump/restore args."""

    host: str
    port: str
    user: str
    password: str
    dbname: str


def _parse_dsn(dsn: str) -> _DsnParts:
    """Parse a ``postgresql://user:pass@host:port/dbname?opts`` DSN.

    libpq accepts the full DSN directly, but we also split out the parts so
    we can pass them as explicit ``--host``/``--port`` etc. to the docker
    invocation (where the DSN's host would be wrong — the container connects
    to localhost, not the host's forwarded port).
    """
    u = urlparse(dsn)
    return _DsnParts(
        host=u.hostname or "localhost",
        port=str(u.port or 5432),
        user=u.username or "kazma",
        password=u.password or "",
        dbname=(u.path or "/kazma").lstrip("/") or "kazma",
    )


# ── Binary discovery ─────────────────────────────────────────────────────


def resolve_pg_dump() -> Sequence[str]:
    """Return the command prefix for invoking ``pg_dump``.

    Tries PATH first, then ``docker exec <container> pg_dump``.
    Raises :class:`PgToolNotFound` if neither is available.
    """
    return _resolve_tool("pg_dump")


def resolve_pg_restore() -> Sequence[str]:
    """Return the command prefix for invoking ``pg_restore``.

    Tries PATH first, then ``docker exec <container> pg_restore``.
    Raises :class:`PgToolNotFound` if neither is available.
    """
    return _resolve_tool("pg_restore")


def _installed_tool(tool: str) -> str | None:
    """*tool* from the Postgres ``kazma setup postgres`` installed (its
    record's ``bin_dir``), when it is there.

    Its tools connect over TCP to the address they are given, so they reach
    the server Kazma uses, wherever it runs. Live 2026-11-06, after the move
    off the container, PATH had no pg_dump and ``KAZMA_DB_CONTAINER`` still
    named the old container: every backup would have dumped that container's
    stale database while it ran, and failed once it was stopped."""
    from kazma_core.postgres_service import installed_bin_dir

    folder = installed_bin_dir()
    if folder is None:
        return None
    path = folder / (f"{tool}.exe" if os.name == "nt" else tool)
    return str(path) if path.is_file() else None


def _resolve_tool(tool: str) -> Sequence[str]:
    # (1) Local binary on PATH.
    if shutil.which(tool):
        return [tool]
    # (1b) The Postgres kazma setup postgres installed: ahead of any container,
    # whose tools reach only the container's own server.
    installed = _installed_tool(tool)
    if installed:
        return [installed]
    # (2) Docker container (the common Kazma deployment shape: the DB runs
    # in a container that HAS the client tools, even when the host doesn't).
    container = os.environ.get("KAZMA_DB_CONTAINER", "").strip() or "kazma-db"
    # Not shutil.which("docker"): a Docker Desktop update dropped the CLI from
    # PATH on 2026-09-25 and every pg dump after it failed while docker and the
    # container were fine. docker_command() (the one route: Kazma's engine
    # through wsl.exe, else the CLI found on PATH, KAZMA_DOCKER_BIN or
    # Docker's own install folders) reaches it either way.
    from kazma_core.docker_cli import docker_command

    probe_cmd = docker_command(["exec", container, "which", tool])
    docker = probe_cmd.argv[0] if probe_cmd is not None else None
    if probe_cmd is not None:
        # Verify the container is reachable before committing to it (avoids
        # a confusing "docker: not found" deep inside the dump call).
        probe = subprocess.run(
            probe_cmd.argv,
            capture_output=True,
            timeout=15,
            env=probe_cmd.env,
        )
        if probe.returncode == 0:
            # PGPASSWORD is injected at dump/restore time via
            # ``_with_docker_pgpassword`` (docker exec does not inherit
            # the host env — audit M-9), and carried into the engine's
            # distro by ``docker_cli.carry_env`` on the wsl.exe route.
            run_cmd = docker_command(["exec", "-i", container, tool])
            if run_cmd is not None:
                return run_cmd.argv
    # (3) Neither — clear error.
    hint_path = f"install PostgreSQL client tools (so '{tool}' is on PATH)"
    hint_docker = (
        f"or set KAZMA_DB_CONTAINER to a running container that has '{tool}' "
        f"(checked with {docker})"
        if docker
        else "or install Docker so the DB container's client tools can be used "
        "(the docker CLI is not on PATH, not at KAZMA_DOCKER_BIN, and not in "
        "Docker's standard install folders)"
    )
    raise PgToolNotFound(
        f"'{tool}' not found on PATH and not reachable via docker exec {container}. "
        f"Either {hint_path}, {hint_docker}."
    )


# ── Dump / restore ───────────────────────────────────────────────────────


def dump_database(
    dsn: str,
    out_path: str | Path,
    *,
    progress=None,
    tables: Sequence[str] | None = None,
    snapshot: str | None = None,
) -> Path:
    """Dump the database at ``dsn`` to ``out_path`` in custom format (-Fc).

    Args:
        dsn: the source ``postgresql://...`` URL (from KAZMA_DATABASE_URL).
        out_path: destination file (overwritten).
        progress: optional callback ``(phase: str)`` for status messages.
        tables: optional explicit table names to dump (one ``-t`` per name).
            None (default) dumps the whole database. The nightly PG backup
            passes its SoT list so a shared DB never leaks a foreign app's
            tables into Kazma's backups.
        snapshot: an id from ``pg_export_snapshot()`` in a transaction that
            stays open until the dump has started: the dump then shows the
            database exactly as that transaction saw it (the coordinated
            document backup reads its file references in the same snapshot).

    Returns:
        The Path to the written dump.

    Raises:
        PgToolNotFound: if pg_dump can't be found.
        PgBridgeError: if pg_dump exits non-zero.

    Note: when pg_dump is invoked via ``docker exec`` (the common case), the
    command runs INSIDE the DB container, so ``dsn``'s host/port (which point
    at the HOST's forwarded port, e.g. 127.0.0.1:5433) are wrong — the
    container's Postgres listens on localhost:5432 internally. We detect the
    docker case and override host/port to the container defaults.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    parts = _parse_dsn(dsn)
    dump_cmd = resolve_pg_dump()
    conn_parts = _docker_adjusted_parts(dump_cmd, parts)
    cmd = list(dump_cmd) + [
        "--no-owner",
        "--no-privileges",
        "-Fc",  # custom format — the only format pg_restore reads
    ]
    for table in tables or ():
        cmd += ["-t", table]
    if snapshot:
        cmd += [f"--snapshot={snapshot}"]
    cmd += [
        "-U", conn_parts.user,
        "-h", conn_parts.host,
        "-p", conn_parts.port,
        conn_parts.dbname,
    ]
    cmd = _with_docker_pgpassword(cmd, parts)
    env = carry_env(cmd, _libpq_env(parts))
    if progress:
        progress(f"pg_dump {conn_parts.dbname}@{conn_parts.host}:{conn_parts.port} -> {out_path.name}")
    logger.info("[pg_bridge] starting dump")
    try:
        from kazma_core.security.file_access import create_private

        if not create_private(out_path):
            raise PgBridgeError(operator_message("settings.restore.not_private"))
        with open(out_path, "wb") as f:
            proc = _run_bounded(
                cmd, what="pg_dump", env=env, stdout=f, stderr=subprocess.PIPE, timeout=1800
            )
    except PgBridgeError:
        out_path.unlink(missing_ok=True)  # a cut-off dump is not a dump
        raise
    if proc.returncode != 0:
        out_path.unlink(missing_ok=True)
        from kazma_core.child_stop import ended_by_kazmas_stop

        raise PgBridgeError(
            f"pg_dump failed (exit {proc.returncode}): "
            f"{proc.stderr.decode(errors='replace').strip()[:500]}",
            interrupted=ended_by_kazmas_stop(proc.returncode),
        )
    size_mb = out_path.stat().st_size / (1024 * 1024)
    logger.info("[pg_bridge] dump wrote %s (%.1f MB)", out_path.name, size_mb)
    return out_path


def _create_kazma_functions(dsn: str) -> None:
    """Create the functions Kazma's table triggers call, in the target.

    ``pg_dump -t`` carries a table's triggers but not the functions they call
    (``db/pg_backup.KAZMA_PG_FUNCTIONS``), so a restore into a fresh database
    could not recreate the trigger. ``CREATE OR REPLACE`` makes this a no-op on
    a database that has them.
    """
    from kazma_core.db.pg_backup import KAZMA_PG_FUNCTIONS

    try:
        import psycopg
    except ImportError as exc:
        raise PgBridgeError("psycopg is required to restore Kazma's trigger functions") from exc
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as conn:
            for ddl in KAZMA_PG_FUNCTIONS.values():
                conn.execute(ddl)
    except psycopg.Error as exc:
        raise PgBridgeError(f"could not create Kazma's trigger functions in the target ({type(exc).__name__})") from exc


def restore_database(
    dump_path: str | Path,
    dsn: str,
    *,
    progress=None,
    strict: bool = True,
    clean: bool = True,
) -> int:
    """Restore a custom-format dump into the database at ``dsn``.

    Clean and reload in one transaction. Every nonzero exit raises
    PgBridgeError. The strict keyword remains for older callers and
    cannot disable this guarantee. Return the stderr line count on success.

    ``clean=False``: drop nothing -- an object of the dump already in the
    target fails the restore, which then changes nothing (the document
    restore into its empty target: a table another writer made meanwhile was
    dropped and made again, its rows lost; recheck 9, R9-1). A failure after
    the transaction committed is a ``PgBridgeError`` with ``restored``.
    """
    dump_path = Path(dump_path)
    if not dump_path.exists():
        raise PgBridgeError(f"dump file not found: {dump_path}")
    parts = _parse_dsn(dsn)
    _create_kazma_functions(dsn)
    restore_cmd = resolve_pg_restore()
    conn_parts = _docker_adjusted_parts(restore_cmd, parts)
    # Keep the destructive option together with its atomicity guarantees.
    restore_flags = (["--clean", "--if-exists", "--single-transaction", "--exit-on-error"] if clean
                     else ["--single-transaction", "--exit-on-error"])
    cmd = list(restore_cmd) + [
        "--no-owner",
        "--no-privileges",
        *restore_flags,
        "-U", conn_parts.user,
        "-h", conn_parts.host,
        "-p", conn_parts.port,
        "-d", conn_parts.dbname,
    ]
    cmd = _with_docker_pgpassword(cmd, parts)
    env = carry_env(cmd, _libpq_env(parts))
    if progress:
        progress(f"pg_restore {dump_path.name} -> {conn_parts.dbname}@{conn_parts.host}:{conn_parts.port}")
    logger.info("[pg_bridge] starting restore")
    proc = None
    try:
        with open(dump_path, "rb") as f:
            proc = _run_bounded(
                cmd, what="pg_restore", env=env, stdin=f, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=3600,
            )
    except OSError as exc:
        if proc is not None and proc.returncode == 0:
            # pg_restore committed; only closing its input failed after.
            raise PgBridgeError("the restore committed, then closing its input failed", restored=True) from exc
        raise
    stderr = proc.stderr.decode(errors="replace")
    if proc.returncode != 0:
        from kazma_core.security.url_credentials import mask_urls_in_text

        detail = mask_urls_in_text(stderr.strip()).replace("\r", " ").replace("\n", " ")
        failure = operator_message("settings.restore.exit", code=proc.returncode)
        raise PgBridgeError(f"{failure}: {detail[:500]}")
    warning_count = sum(1 for line in stderr.splitlines() if line.strip())
    logger.info(
        "[pg_bridge] restore complete (exit %d, %d stderr lines)",
        proc.returncode,
        warning_count,
    )
    from kazma_core.db.pg_helpers import store_errors

    try:
        _close_kazma_functions(dsn, progress)
    except store_errors() as exc:
        raise PgBridgeError(f"the restore committed, then failed ({type(exc).__name__})", restored=True) from exc
    return warning_count


def _close_kazma_functions(dsn: str, progress=None) -> None:
    """PUBLIC may run none of Kazma's functions after the restore. A whole
    dump (the migration bundle's) restored with ``--clean --no-privileges``
    makes them again with PUBLIC's default (Spaces S4-01 step 2 delta review
    N1). Said, never fatal: the rows are restored."""
    from kazma_core.db.pg_backup import revoke_public_execute

    problem = revoke_public_execute(dsn)
    if problem and progress:
        progress(f"PUBLIC may still run Kazma's functions ({problem}): "
                 "python scripts/row_security.py apply takes it away")


# ── Helpers ──────────────────────────────────────────────────────────────


def _libpq_env(parts: _DsnParts) -> dict[str, str]:
    """Build the environment for pg_dump/restore, injecting the password.

    libpq reads PGPASSWORD so we don't expose it on the command line (which
    would leak via process listings). Inherits the rest of os.environ.
    """
    env = dict(os.environ)
    if parts.password:
        env["PGPASSWORD"] = parts.password
    return env


def _docker_adjusted_parts(tool_cmd: Sequence[str], parts: _DsnParts) -> _DsnParts:
    """Return connection params adjusted for whether the tool runs in Docker.

    When pg_dump/pg_restore are invoked via ``docker exec``, the process runs
    INSIDE the DB container, where Postgres listens on ``localhost:5432`` —
    NOT the host's forwarded port (e.g. ``127.0.0.1:5433``) that the DSN
    points at. Connecting to the DSN's host/port from inside the container
    fails with "connection refused". So when the tool command starts with
    ``docker exec``, override host→localhost and port→5432 (the container
    internal default); leave a local-binary invocation untouched.

    Override the internal port with ``KAZMA_DB_INTERNAL_PORT`` if your
    container listens elsewhere.
    """
    from kazma_core.docker_cli import is_docker_exec

    if is_docker_exec(tool_cmd):
        internal_port = os.environ.get("KAZMA_DB_INTERNAL_PORT", "5432").strip() or "5432"
        return _DsnParts(
            host="localhost",
            port=internal_port,
            user=parts.user,
            password=parts.password,
            dbname=parts.dbname,
        )
    return parts


def _with_docker_pgpassword(cmd: Sequence[str], parts: _DsnParts) -> list[str]:
    """Insert ``-e PGPASSWORD`` into a ``docker exec`` argv (audit M-9).

    ``docker exec`` does not inherit the host process environment, so
    ``_libpq_env`` alone never reaches libpq inside the container. The NAME
    alone: docker forwards its value from the CLI's own environment, which
    ``_libpq_env`` sets. ``PGPASSWORD=<pw>`` in the argv was readable in any
    process listing for the whole dump, and a timeout's message (the full
    argv) put it in kazma.log (audit 2026-10-26 AUD-091).
    """
    from kazma_core.docker_cli import docker_args_start

    out = list(cmd)
    if not parts.password:
        return out
    start = docker_args_start(out)
    if start is None or len(out) < start + 3 or out[start] != "exec":
        return out
    i = start + 1
    while i < len(out) and out[i].startswith("-") and out[i] not in ("-e", "--env"):
        i += 1
    out[i:i] = ["-e", "PGPASSWORD"]
    return out


def _run_bounded(cmd: Sequence[str], *, what: str, timeout: float, **kwargs: Any) -> Any:
    """``subprocess.run`` whose timeout never carries the argv: a
    ``TimeoutExpired`` prints the whole command, connection details included."""
    try:
        return subprocess.run(list(cmd), timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        raise PgBridgeError(f"{what} did not finish within {int(timeout)} s") from None


def _redact_cmd(cmd: Sequence[str]) -> list[str]:
    """Log-safe argv: never print PGPASSWORD or DSN userinfo."""
    out: list[str] = []
    hide_next = False
    for part in cmd:
        if hide_next:
            out.append("PGPASSWORD=***" if "PASSWORD" in part.upper() else "***")
            hide_next = False
            continue
        if part in ("-e", "--env"):
            out.append(part)
            hide_next = True
            continue
        if part.startswith("PGPASSWORD="):
            out.append("PGPASSWORD=***")
            continue
        out.append(_redact(part))
    return out


def _redact(s: str) -> str:
    """Redact a potential secret in a command-line token for log safety: an
    address cut to its start; otherwise the shared text masker
    (``url_credentials.mask_urls_in_text``: a credential phrase in either
    language, a fullwidth colon's value, and every token shape)."""
    from kazma_core.security.url_credentials import mask_urls_in_text

    return s if len(s) <= 4 else s[:2] + "…" if any(c in s for c in ":/@") else mask_urls_in_text(s)
