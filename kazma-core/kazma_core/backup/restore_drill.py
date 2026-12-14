"""Prove a backup can be restored, without restoring it over anything.

A backup nobody has ever restored is a hypothesis. The audit asked for a
rehearsed restore; building one surfaced that Kazma has no restore path for
universal backups at all -- settings, memory and Postgres each have one, but
nothing reassembles the 954 MB folder of SQLite DBs, assets, .env and work
artifacts. There is currently nothing to rehearse.

So this is the half that can be done safely, and it is worth more than it
sounds: verify that what was written back is *readable*. It never writes
into the live data directory and never touches a live database.

It checks the things that actually go wrong with backups:

* every SQLite file passes ``PRAGMA integrity_check`` -- copied to scratch
  first, so the backup itself is only ever read, and because a torn WAL
  copy passes a file-exists check while failing to open
* the Postgres dump parses as an archive, via ``pg_restore --list``, which
  reads the table of contents and writes to no database. A dump truncated
  by a full disk keeps a valid PGDMP header and a broken TOC, and only
  this catches it
* ``.env`` is present -- it holds KAZMA_SECRET, and without it the
  backed-up encrypted vault is unrecoverable. A backup that restores
  everything except the key to read it is not a backup
* the manifest is present, parses, and records no failed databases

Exit code is non-zero when the backup fails, so this is usable as a
scheduled check rather than something a human must remember to run.
"""

from __future__ import annotations

import json
import logging
import shutil
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazma_core.language_lock import operator_message

logger = logging.getLogger(__name__)

__all__ = ["DrillResult", "verify_backup", "run_drill", "drill_scheduler",
           "DRILL_INTERVAL_HOURS", "run_deep_drill", "deep_drill_is_due",
           "DEEP_DRILL_INTERVAL_HOURS", "run_cloud_drill", "sweep_drill_leftovers"]

# pg_restore --list on a multi-GB archive reads only the TOC, but a busy or
# containerised host can still be slow. Generous on purpose: a false failure
# here would teach an operator to ignore the drill.
_PG_LIST_TIMEOUT_S = 300


@dataclass
class DrillResult:
    """What the drill found. ``ok`` is the whole verdict."""

    backup_dir: str
    ok: bool = True
    checks: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, ok: bool | None, detail: str = "", *, copying: bool = False) -> None:
        """Record evidence: True verified, False failed, None unverified.

        The legacy boolean remains fail-closed for callers checking ``ok``.
        ``status`` preserves the distinction between corruption and an absent
        verifier, so neither CLI nor alerting needs to infer it from prose.
        *copying* marks an unverified check whose copy is still on its way
        (:func:`_missing_copy`, ``copy_window``): no alert, and the drill is
        run again once the window has passed.
        """
        status = "passed" if ok is True else "failed" if ok is False else "unverified"
        row: dict[str, Any] = {"check": name, "ok": ok is True, "status": status, "detail": detail}
        if copying and ok is None:
            row["copying"] = True
        self.checks.append(row)
        if ok is not True:
            self.ok = False

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if c["status"] == "failed"]

    @property
    def unverified(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if c["status"] == "unverified"]

    @property
    def copying(self) -> list[dict[str, Any]]:
        """The unverified checks whose copy is still on its way."""
        return [c for c in self.checks if c.get("copying")]

    @property
    def only_copying(self) -> bool:
        """Nothing failed, and everything not verified is a copy still on
        its way: not a failure, and nobody is alerted."""
        return not self.failures and bool(self.unverified) and all(c.get("copying") for c in self.unverified)

    @property
    def verdict(self) -> str:
        if self.failures:
            return "FAIL"
        if self.unverified:
            return "UNVERIFIED"
        return "PASS" if self.ok else "FAIL"

    def summary(self) -> str:
        passed = sum(c["status"] == "passed" for c in self.checks)
        text = (
            f"{self.verdict}: {passed}/{len(self.checks)} checks "
            f"passed for {Path(self.backup_dir).name or '(none)'}"
            f" ({len(self.failures)} failed, {len(self.unverified)} unverified)"
        )
        # Name them. On 2026-09-21 the log said only "deep: FAIL: 3/4 checks
        # passed", so which check failed survived only in a Telegram message.
        for label, rows in (("failed", self.failures), ("unverified", self.unverified)):
            if rows:
                text += f"; {label}: " + ", ".join(
                    c["check"] + (f" ({str(c['detail'])[:120]})" if c["detail"] else "")
                    for c in rows[:6]
                )
        return text


def _norm(rel: str) -> str:
    """One spelling for a relative path, so Windows and POSIX agree."""
    return str(rel).replace("\\", "/").strip("/").lower()


def _source_table_counts(backup: Path) -> dict[str, int | None]:
    """What each database held AT THE SOURCE, per the backup's own manifest.

    Read from the manifest rather than the live data directory on purpose:
    a restore drill may run against an offsite copy on a host that has no
    live install at all, and the live file has moved on regardless. The
    manifest is the only record of what was true when the copy was taken.

    Missing key -> not recorded (older backup). Distinct from 0.
    """
    out: dict[str, int | None] = {}
    try:
        m = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        for item in (m.get("databases") or {}).get("items") or []:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            if not path:
                continue
            if "source_tables" in item:
                val = item.get("source_tables")
                out[_norm(path)] = val if isinstance(val, int) else None
    except Exception:  # noqa: BLE001
        logger.debug("[drill] could not read source table counts", exc_info=True)
    return out


def _check_sqlite(
    path: Path,
    scratch: Path,
    res: DrillResult,
    source_tables: int | None = None,
) -> None:
    """Copy to scratch and integrity-check. Never opens the backup in place.

    *source_tables* is what the manifest recorded for this database at the
    moment it was copied. Without it, "no tables" is ambiguous: a truncated
    backup of a real database and a faithful copy of an empty file are
    byte-identical, and `integrity_check` passes on both.
    """
    name = path.name
    target = scratch / name
    try:
        shutil.copy2(path, target)
    except Exception as exc:  # noqa: BLE001
        res.add(f"sqlite:{name}", False, f"could not copy out: {exc}")
        return
    try:
        from kazma_core.db.sqlite_session import connect_read_only
        conn = connect_read_only(target, snapshot=True)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            verdict = (row[0] if row else "") or ""
            tables = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        res.add(f"sqlite:{name}", False, f"will not open: {exc}")
        return
    if verdict.lower() != "ok":
        res.add(f"sqlite:{name}", False, f"integrity_check: {verdict[:120]}")
        return
    if tables == 0:
        # `integrity_check` passes on an empty file: structurally perfect and
        # completely worthless. A backup that saved nothing must not read as a
        # backup that saved everything.
        #
        # But an empty SOURCE is a different fact, and this check could not
        # tell them apart. On the operator's install two 0-byte orphans
        # (kazma.db, ops.db - created months ago, never written to) failed
        # the drill every single night under the headline "a backup cannot be
        # restored". Nothing was at risk; there was nothing in them. An alert
        # that cries wolf daily trains you to ignore the night it is right.
        if source_tables == 0:
            res.add(
                f"sqlite:{name}", True,
                "empty at source - copied faithfully, nothing to lose",
            )
            return
        if source_tables is None:
            res.add(
                f"sqlite:{name}", False,
                "contains no tables, and the manifest does not record what "
                "the source held (backup predates the check) - verify by hand",
            )
            return
        res.add(
            f"sqlite:{name}", False,
            f"THE SOURCE HAD {source_tables} TABLES; the backup has none",
        )
        return
    res.add(f"sqlite:{name}", True, f"{tables} tables")


def _check_forget_journal(scratch: Path, res: DrillResult) -> None:
    """Restoring this backup's memory database does not undo the forgets made
    since (Memory audit M10): the forget journal, outside it, names them, and
    they are applied again at boot. Reads the journal; writes nothing."""
    state = scratch / "memory_state.db"
    if not state.is_file():
        return
    try:
        from kazma_core.memory.forget_journal import journaled_seqs

        seqs = journaled_seqs()
        from kazma_core.db.sqlite_session import connect_read_only
        conn = connect_read_only(state, snapshot=True)
        try:
            try:
                applied = {int(r[0]) for r in conn.execute("SELECT seq FROM memory_forget_applied")}
            except sqlite3.OperationalError:  # a backup from before the journal
                applied = set()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - the drill reports, never raises
        res.add("memory:forget_journal", False, f"the forget journal cannot be read: {exc}")
        return
    replay = [s for s in seqs if s not in applied]
    res.add(
        "memory:forget_journal", True,
        f"{len(seqs)} forget(s) journaled; restoring this backup, the {len(replay)} made since "
        "it are applied again at boot",
    )


def _check_vault_opens(backup: Path, res: DrillResult) -> None:
    """Prove the backup's own ``.env`` key decrypts the backup's own vault.

    The highest-consequence check here, and one of the cheapest. Every other
    check can pass while this fails, and the result is a backup whose every
    secret — provider keys, connector tokens, OAuth credentials — is
    permanently unreadable. `.env` being *present* proved nothing: a stale or
    rotated ``KAZMA_VAULT_KEY`` sits in a file of exactly the right size.

    Reads only, in a subprocess-free way, and never touches the live vault:
    the key is loaded from the backup's `.env` and applied to a COPY of the
    backup's vault.db.
    """
    env_file = backup / ".env"
    vault_db = backup / "dbs" / "vault.db"
    if not env_file.is_file():
        return  # already reported by env:present
    if not vault_db.is_file():
        # An install with the vault disabled has no vault.db, and calling that
        # a broken backup is a false alarm. Only a vault that EXISTS and will
        # not open is a finding.
        return

    key = ""
    try:
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip().lstrip("﻿")
            if line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if name.strip().removeprefix("export ").strip() == "KAZMA_VAULT_KEY":
                key = value.strip().strip("'\"")
    except Exception as exc:  # noqa: BLE001
        res.add("vault:key", False, f"could not read .env: {exc}")
        return

    if not key:
        res.add(
            "vault:key", False,
            "no KAZMA_VAULT_KEY in the backup's .env -- every encrypted secret "
            "in this backup is unrecoverable",
        )
        return

    import os
    import tempfile

    scratch = Path(tempfile.mkdtemp(prefix="kazma-vault-drill-"))
    previous = os.environ.get("KAZMA_VAULT_KEY")
    vault = None
    try:
        from kazma_core.security.file_access import write_private

        copy = scratch / "vault.db"
        # Bring the WAL sidecars along. A SQLite file copied without its -wal
        # loses every write that has not been checkpointed — the copy opens
        # cleanly and reports "no such table", which would read here as a
        # broken vault. Backups written through the online backup API have no
        # sidecar; one produced any other way might. The three are READ
        # together first, then written (the vault's copy readable by this
        # account only): restricting takes a moment, and a writer that
        # checkpoints meanwhile would leave the sidecars gone and the copied
        # database empty.
        vault_bytes = vault_db.read_bytes()
        sides = {suffix: vault_db.with_name(vault_db.name + suffix) for suffix in ("-wal", "-shm")}
        side_bytes = {suffix: side.read_bytes() for suffix, side in sides.items() if side.is_file()}
        write_private(copy, vault_bytes)  # a copy of the vault: this account only
        for suffix, data in side_bytes.items():
            copy.with_name(copy.name + suffix).write_bytes(data)
        os.environ["KAZMA_VAULT_KEY"] = key
        from kazma_core.db.sqlite_session import connect_read_only
        from kazma_core.security.vault import SecretVault

        # How many secret ROWS exist, read straight from SQL. This is the
        # question `list_secrets()` cannot answer: with the WRONG key it comes
        # back empty, which is indistinguishable from a vault that holds
        # nothing — so a stale key read as "no secrets stored" and PASSED.
        # Caught by the test for exactly that case.
        con = connect_read_only(copy, snapshot=True)
        try:
            rows = con.execute("SELECT count(*) FROM secrets").fetchone()[0]
        finally:
            con.close()

        if rows == 0:
            # Genuinely empty: an install with no secrets yet. Calling that a
            # broken backup would be a false alarm.
            res.add("vault:decrypt", True, "vault opens; no secrets stored")
            return

        vault = SecretVault(db_path=str(copy))
        # Decrypt each sample AS ITS OWN TENANT. `retrieve(name)` with no
        # argument resolves the ambient ContextVar, and the drill runs
        # context-less — so every tenant-scoped row came back None and was
        # counted as "did not open". On this install 34 of 67 rows are scoped
        # to `default`, so a sample of five could easily report "the backup's
        # key opens NOTHING" about a backup whose key is perfectly fine.
        # A false alarm on recoverability is worse than no drill: it sends the
        # operator to rebuild a vault that was never broken.
        # ``sample_opens`` judges each row as the row it is: a read by name
        # answers by the caller's space once Spaces is enforced (S1-18), and
        # the drill has none.
        sample = vault.sample_opens(5)
        opened = sum(1 for _name, ok in sample if ok)
        names = [n for n, _ in sample]
        res.add(
            "vault:decrypt", opened > 0,
            f"{opened}/{min(5, len(names))} sampled secrets decrypt "
            f"({rows} stored)" if opened
            else f"the backup's key opens NOTHING -- {rows} stored secret(s) "
                 "are unrecoverable from this backup",
        )
        # A space's secrets are sealed with its own key, kept in the same
        # file (Spaces S1-26). The sample above can hit the install's rows
        # only, so every row that names a space key is judged here: one
        # whose key is gone or does not unwrap is lost with this backup.
        keys = vault.key_report()
        sealed = sum(keys["sealed"].values())
        if sealed or keys["broken"]:
            res.add(
                "vault:space_keys", keys["broken"] == 0,
                f"{sealed} secret(s) sealed with a space's key open "
                f"({len(keys['keys'])} space key(s))" if keys["broken"] == 0
                else f"{keys['broken']} secret(s) name a space key this backup "
                     "does not hold or cannot unwrap: unrecoverable from this backup",
            )
    except Exception as exc:  # noqa: BLE001
        res.add("vault:decrypt", False, f"vault will not open: {exc}")
    finally:
        if previous is None:
            os.environ.pop("KAZMA_VAULT_KEY", None)
        else:
            os.environ["KAZMA_VAULT_KEY"] = previous
        # Closed before the removal: an open connection kept the copy of the
        # vault on Windows, and every drill left one in the temp folder
        # (2026-11-14: 146). A copy that cannot be removed is said.
        if vault is not None:
            vault.close()
        shutil.rmtree(scratch, ignore_errors=True)
        if scratch.exists():
            logger.warning("[restore-drill] could not remove the vault copy in %s", scratch)


def _check_completeness(backup: Path, res: DrillResult) -> None:
    """Is everything the backup CLAIMED to save actually on disk?

    Checked against the backup's own manifest rather than the live data
    directory. A first version compared the two and flagged 238 "missing"
    databases — the 212 per-repo `code-index` stores among them — because the
    drill can be pointed at any backup, including one from another install or
    another day, and "what is on this machine right now" is simply not the
    question a backup can be asked.

    What the manifest CAN be held to is its own word: every database it says
    it saved must be there, and readable. The complementary failure — a store
    that was never attempted — is recorded by the backup itself and is already
    read out of the manifest as `manifest:databases`.
    """
    manifest = backup / "manifest.json"
    if not manifest.is_file():
        return  # already reported by manifest:present
    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
        items = ((m.get("databases") or {}).get("items")) or []
    except Exception as exc:  # noqa: BLE001
        res.add("complete:databases", False, f"manifest unreadable: {exc}")
        return
    if not items:
        return

    dbs_root = backup / "dbs"
    missing = [
        str(it.get("path") or "")
        for it in items
        if not it.get("error") and not (dbs_root / str(it.get("path") or "")).is_file()
    ]
    res.add(
        "complete:databases", not missing,
        f"all {len(items)} recorded databases are present" if not missing
        else f"{len(missing)} database(s) the manifest claims are NOT on disk: "
             + ", ".join(missing[:5]) + ("…" if len(missing) > 5 else ""),
    )


def _run_pg_restore(
    prefix: list[str],
    dump: Path,
    args: list[str],
    **kw: Any,
) -> subprocess.CompletedProcess:
    """Run ``pg_restore`` over *dump*, by host path or by stdin as needed.

    ``resolve_pg_restore`` may hand back
    ``docker exec -i <container> pg_restore``. That binary runs INSIDE the
    container and cannot see a host path, so the archive has to arrive on
    stdin instead.

    Both drill tiers go through this function, because only one of them used
    to know. The TOC check learned it on its first live run and started
    piping; the deep data check was added a week later, kept
    ``[*prefix, "--file=-", str(dump)]``, and therefore never once verified a
    data section on a containerised Postgres. Nobody noticed because the deep
    tier fires every 168 hours: it failed on its FIRST scheduled run, seven
    days after it landed, with

        could not open input file "C:\\Users\\...\\pg_shared_*.dump"

    which reads like a missing or corrupt backup. The dump was 1.9 GB and
    perfectly healthy; only the drill was broken, which is the worst way for
    a backup check to fail — it cries wolf about the one thing you cannot
    afford to doubt.

    One function so the third caller cannot repeat it.
    """
    from kazma_core.docker_cli import carry_env, is_docker_exec

    if is_docker_exec(prefix):
        cmd = [*prefix, *args]
        # A value taken by name (-e PGPASSWORD) reaches the engine's distro
        # on the wsl.exe route (WSLENV), never on the command line.
        kw["env"] = carry_env(cmd, kw.get("env"))
        with dump.open("rb") as fh:
            return subprocess.run(cmd, stdin=fh, **kw)
    return subprocess.run([*prefix, *args, str(dump)], **kw)


def _check_pg_dump(dump: Path, res: DrillResult) -> None:
    """Parse the archive TOC. Reads only; writes to no database."""
    try:
        with dump.open("rb") as fh:
            head = fh.read(5)
    except Exception as exc:  # noqa: BLE001
        res.add("postgres:header", False, f"unreadable: {exc}")
        return
    if head[:5] != b"PGDMP":
        res.add("postgres:header", False, "missing PGDMP magic")
        return
    res.add("postgres:header", True, f"{dump.stat().st_size // (1024 * 1024)} MB")

    try:
        from kazma_core.migration.pg_bridge import resolve_pg_restore

        prefix = list(resolve_pg_restore())
    except Exception as exc:  # noqa: BLE001
        res.add("postgres:toc", None, f"pg_restore unavailable, header only ({exc}); install PostgreSQL client tools")
        return

    # Host path vs stdin is decided in one place now -- see _run_pg_restore.
    try:
        proc = _run_pg_restore(
            prefix, dump, ["--list"], capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=_PG_LIST_TIMEOUT_S, check=False,
        )
    except Exception as exc:  # noqa: BLE001
        res.add("postgres:toc", False, f"pg_restore --list would not run: {exc}")
        return
    if proc.returncode != 0:
        res.add("postgres:toc", False,
                f"archive will not parse: {(proc.stderr or '')[:160]}")
        return
    entries = [ln for ln in proc.stdout.splitlines()
               if ln.strip() and not ln.startswith(";")]
    if not entries:
        res.add("postgres:toc", False, "archive parses but contains nothing")
        return
    res.add("postgres:toc", True, f"{len(entries)} archive entries")


def verify_backup(
    backup_dir: str | Path,
    *,
    scratch_dir: str | Path | None = None,
    pg_dump: str | Path | None = None,
) -> DrillResult:
    """Verify one backup directory is readable. Never writes to live data."""
    d = Path(backup_dir)
    res = DrillResult(backup_dir=str(d))
    if not d.is_dir():
        res.add("backup:exists", False, "not a directory")
        return res
    res.add("backup:exists", True)

    manifest = d / "manifest.json"
    if not manifest.is_file():
        res.add("manifest:present", False, "manifest.json missing")
    else:
        try:
            m = json.loads(manifest.read_text(encoding="utf-8"))
            res.add("manifest:present", True, f"version {m.get('version')}")
            failed = int((m.get("databases") or {}).get("failed") or 0)
            res.add(
                "manifest:databases", failed == 0,
                f"{failed} database(s) failed at backup time" if failed
                else "no failures recorded",
            )
        except Exception as exc:  # noqa: BLE001
            res.add("manifest:present", False, f"will not parse: {exc}")

    has_env = (d / ".env").is_file()
    res.add(
        "env:present", has_env,
        "" if has_env else "no .env -- the encrypted vault could not be decrypted",
    )

    dbs = sorted((d / "dbs").rglob("*.db")) if (d / "dbs").is_dir() else []
    if not dbs:
        res.add("sqlite:any", False, "no SQLite databases found in dbs/")

    owns_scratch = scratch_dir is None
    scratch = Path(scratch_dir or tempfile.mkdtemp(prefix="kazma-drill-"))
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        _src_tables = _source_table_counts(d)
        for db in dbs:
            try:
                _key = _norm(str(db.relative_to(d / "dbs")))
            except ValueError:
                _key = _norm(db.name)
            _check_sqlite(db, scratch, res, _src_tables.get(_key))
        _check_vault_opens(d, res)
        _check_completeness(d, res)
        _check_forget_journal(scratch, res)
    finally:
        if owns_scratch:
            shutil.rmtree(scratch, ignore_errors=True)

    if pg_dump is not None:
        _check_pg_dump(Path(pg_dump), res)
    return res


def _check_pg_data_section(dump: Path, res: DrillResult) -> None:
    """Stream the WHOLE archive through pg_restore, not just its table of
    contents.

    ``pg_restore --list`` reads the TOC, which in a custom-format dump sits at
    the front — so a file truncated mid-data lists perfectly and passes. This
    restores to a plain-SQL stream and throws the output away, which forces
    every data block to be read and decompressed. Corruption or truncation
    anywhere in the 1.9 GB fails here.

    No database is touched and none is needed: the risk of a restore rehearsal
    without any of the risk of restoring.
    """
    try:
        from kazma_core.migration.pg_bridge import resolve_pg_restore

        prefix = list(resolve_pg_restore())
    except Exception as exc:  # noqa: BLE001
        res.add("postgres:data", None, f"pg_restore unavailable ({exc}); install PostgreSQL client tools")
        return

    started = time.time()
    try:
        with open(os.devnull, "wb") as sink:
            # Was [*prefix, "--file=-", str(dump)] -- a host path handed to a
            # pg_restore running inside the container. See _run_pg_restore.
            proc = _run_pg_restore(
                prefix, dump, ["--file=-"],
                stdout=sink,
                stderr=subprocess.PIPE,
                timeout=_DEEP_PG_TIMEOUT_S,
            )
    except subprocess.TimeoutExpired:
        res.add(
            "postgres:data", False,
            f"pg_restore did not finish within {_DEEP_PG_TIMEOUT_S}s",
        )
        return
    except Exception as exc:  # noqa: BLE001
        res.add("postgres:data", False, f"could not run pg_restore: {exc}")
        return

    elapsed = time.time() - started
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()
        res.add(
            "postgres:data", False,
            f"the archive does not read back: {err[:200]}",
        )
        return
    mb = dump.stat().st_size // (1024 * 1024)
    res.add("postgres:data", True, f"{mb} MB streamed in {elapsed:.0f}s")


def _is_locked_error(text: str | None) -> bool:
    """True when restic refused because the repository is locked.

    Matched on restic's own wording: "unable to create lock in backend:
    repository is already locked by PID ... on <host>".
    """
    t = (text or "").lower()
    return "already locked" in t or "unable to create lock" in t


def _check_restic_data(res: DrillResult) -> None:
    """Re-read and re-hash a slice of the restic packs.

    ``restic check`` alone verifies structure — it cannot see bit rot in the
    stored data, which is the failure that makes a repository look perfect and
    restore garbage. A subset each week eventually covers the whole repo at a
    cost measured in minutes.
    """
    try:
        from kazma_core.backup import restic_repo
    except Exception as exc:  # noqa: BLE001
        res.add("restic:data", None, f"restic layer unavailable ({exc}); unverified")
        return

    if not restic_repo.restic_available():
        if any(restic_repo.repo_paths().values()):
            res.add("restic:data", None, "restic is not installed; configured repositories unverified")
        return
    password, _ = restic_repo.ensure_password()
    if not password:
        res.add(
            "restic:data", False,
            "no repository passphrase -- the snapshots cannot be verified OR "
            "restored",
        )
        return

    for scope, repo in restic_repo.repo_paths().items():
        if not repo:
            continue
        out = restic_repo.check(
            repo, password, read_data_subset=_DEEP_RESTIC_SUBSET
        )

        if not out.ok and _is_locked_error(out.error):
            # Two very different things produce this one message.
            #
            # A DEAD owner's lock is the dangerous one: restic_repo.unlock_stale
            # documents that a killed restic leaves an EXCLUSIVE lock and every
            # later backup then fails, "while the schedule keeps reporting that
            # it ran". Clearing it here fixes the backups, not just the drill.
            # `unlock` without --remove-all only removes locks restic itself
            # judges stale, so this is safe against a live repository.
            restic_repo.unlock_stale(repo, password)
            out = restic_repo.check(
                repo, password, read_data_subset=_DEEP_RESTIC_SUBSET
            )

        if not out.ok and _is_locked_error(out.error):
            # Still locked after the dead ones were cleared, so a LIVE backup
            # holds it. A backup in progress is health. Reporting it as "a
            # backup cannot be restored" is a false alarm of exactly the kind
            # this drill exists to avoid being -- observed 2026-09-21, when a
            # manual deep run collided with the scheduled pg snapshot and the
            # repository was provably fine seconds later.
            #
            # A collision proves neither corruption nor successful verification.
            # Preserve that uncertainty in the structured verdict and warning.
            res.add(
                f"restic:{scope}", None,
                "a backup holds the repository lock; packs NOT re-read this "
                "pass; verification must be retried",
            )
            continue

        res.add(
            f"restic:{scope}", bool(out.ok),
            f"{_DEEP_RESTIC_SUBSET} of packs re-read" if out.ok
            else (out.error or "check failed")[:200],
        )


def _check_offsite_object(backup: Path, res: DrillResult) -> None:
    """Read the offsite copy back.

    ``offsite.ok: true`` in a manifest records that an upload returned 200. A
    remote that accepts writes and stores nothing returns 200 too, and the
    local disk dying is the one scenario the offsite copy exists for — so the
    claim was never worth more than the moment it was made.

    HEADs the object and compares its length against the bytes the upload
    reported sending. A provider without ``stat_file`` is reported as
    unverifiable rather than assumed good.
    """
    manifest = backup / "manifest.json"
    if not manifest.is_file():
        return
    try:
        off = (json.loads(manifest.read_text(encoding="utf-8")).get("offsite")) or {}
    except Exception:  # noqa: BLE001
        return
    if off.get("skipped"):
        return  # deliberately disabled -- not a failure
    if off.get("status") == "pending":
        # The manifest is written with the zip's upload "in flight" and
        # rewritten with its outcome when the upload ends: still pending is
        # an upload under way, or one a stop cut short.
        from kazma_core.backup import copy_window

        _missing_copy(res, "offsite:object", "the zip's upload never finished: the manifest still says it is "
                      "in flight", copy_window.universal_copying(int(backup.name) if backup.name.isdigit() else 0))
        return
    if not off.get("ok"):
        res.add("offsite:object", False, f"upload failed: {str(off.get('error'))[:160]}")
        return

    remote_name = f"{backup.name}.zip"
    try:
        from kazma_core.backup.cloud_sync import get_sync_provider

        provider = get_sync_provider()
    except Exception as exc:  # noqa: BLE001
        res.add("offsite:object", None, f"provider unavailable ({exc}); unverified")
        return
    if provider is None:
        res.add("offsite:object", None, "upload recorded but no cloud provider configured; unverified")
        return
    if not hasattr(provider, "stat_file"):
        res.add(
            "offsite:object", None,
            f"{type(provider).__name__} cannot read an object back; unverified",
        )
        return

    from kazma_core.eventloop import run_coroutine_sync

    # On a loop of its own wherever the drill runs (its scheduler's thread, a
    # command): called where a loop ran, asyncio.run raised and the object
    # was said "not verifiable" (2026-12-05).
    try:
        stat = run_coroutine_sync(provider.stat_file(remote_name), name="kazma-drill-offsite-stat")
    except Exception as exc:  # noqa: BLE001
        res.add("offsite:object", False, f"could not read it back: {exc}")
        return

    if not stat.get("ok"):
        res.add(
            "offsite:object", False,
            f"{remote_name} is not readable offsite: {stat.get('error')}",
        )
        return

    expected = int(off.get("size") or 0)
    got = int(stat.get("size") or 0)
    if expected and got != expected:
        res.add(
            "offsite:object", False,
            f"offsite copy is {got} bytes, the upload sent {expected}",
        )
        return
    res.add(
        "offsite:object", True,
        f"{got // 1024 // 1024} MB present offsite"
        + ("" if expected else " (size not recorded at upload time)"),
    )


def _merge(res: DrillResult, inner: DrillResult, prefix: str) -> None:
    """Add *inner*'s checks to *res*, each named ``<prefix><check>``, with its
    status kept (passed, failed, unverified)."""
    for c in inner.checks:
        ok = True if c["status"] == "passed" else False if c["status"] == "failed" else None
        res.add(f"{prefix}{c['check']}", ok, c["detail"], copying=bool(c.get("copying")))


def _missing_copy(res: DrillResult, name: str, detail: str, copying: str) -> None:
    """A copy the drill looked for is not there. *copying* is the window's
    answer (``copy_window``): while the copy is still on its way the check
    is unverified and says so, never a failure; once the window has passed
    (or nothing was writing it) it is a failure, as it always was. Every
    check of ``copy_window.CHECKS`` fails only through here (the gate)."""
    if copying:
        res.add(name, None, f"still being copied: {copying}", copying=True)
    else:
        res.add(name, False, detail)


def _newest_local_generation() -> int:
    """The newest complete universal backup made here (its epoch), or 0."""
    from kazma_core.backup.universal import _newest_complete, _universal_dir

    base = _universal_dir()
    folders = sorted((p for p in base.iterdir() if p.is_dir() and p.name.isdigit()),
                     key=lambda p: int(p.name), reverse=True) if base.is_dir() else []
    newest = _newest_complete(folders)
    return int(newest.name) if newest is not None else 0


def _cloud_drill(res: DrillResult, scratch: Path) -> None:
    """The body of :func:`run_cloud_drill` (its checks into *res*)."""
    from kazma_core.backup import copy_window, encrypted_cloud, restic_repo
    from kazma_core.backup import restore as restore_mod

    repo = encrypted_cloud.repo_for_backup()
    if not repo:
        res.add("cloud:configured", None, "the encrypted cloud copy is off or has no bucket; nothing to prove")
        return
    if not restic_repo.restic_available():
        res.add("cloud:restic", None, "restic is not installed; the encrypted cloud copy is unverified")
        return
    password, _ = restic_repo.ensure_password()
    if not password:
        res.add("cloud:passphrase", False, "no restic passphrase: the encrypted cloud copy cannot be read")
        return
    try:
        points = restore_mod.list_restore_points(repo, password)
    except restore_mod._SnapshotListError as exc:
        res.add("cloud:list", False, str(exc)[:200])
        return
    if not points:
        _missing_copy(res, "cloud:generation", "no backup has been copied to the encrypted cloud copy yet",
                      copy_window.universal_copying(_newest_local_generation()))
        return
    point = restore_mod.select_point(points)
    if point is None:  # never: points is not empty
        return
    res.backup_dir = f"cloud {point.generation}"
    local = _newest_local_generation()
    if point.generation >= local:
        res.add("cloud:current", True, f"generation {point.generation}")
    else:
        _missing_copy(res, "cloud:current",
                      f"the newest backup here ({local}) is not in the cloud copy; its newest is {point.generation}",
                      copy_window.universal_copying(local))

    restored = scratch / "universal"
    got = restic_repo.restore(repo, password, str(restored), snapshot=point.snapshot_id)
    res.add("cloud:restore", got.ok, (got.error or "")[:200] or f"snapshot {point.snapshot_id} restored")
    if not got.ok:
        return
    root = restore_mod._find_backup_root(restored)
    if root is None:
        res.add("cloud:locate", False, "the restored snapshot holds no manifest.json with a dbs/ folder")
        return
    # The daily drill's own checks on what came back from the cloud: the
    # manifest, .env, every database's integrity and tables, the vault opens
    # with the backup's own key, completeness against the manifest.
    _merge(res, verify_backup(root, scratch_dir=scratch / "verify"), "cloud:")

    snapshot, expected = restore_mod._paired_dump(point, root)
    if snapshot:
        pg_dir = scratch / "pg"
        pg_got = restic_repo.restore(repo, password, str(pg_dir), snapshot=snapshot)
        dump = restore_mod._matching_dump(pg_dir, expected) if pg_got.ok else None
        if dump:
            inner = DrillResult(backup_dir=str(dump))
            _check_pg_dump(dump, inner)
            _merge(res, inner, "cloud:")
        else:
            res.add("cloud:postgres", False, (pg_got.error or "")[:200] or operator_message("settings.restore.expected", name=expected))
    elif restore_mod._postgres_not_used(root):
        res.add("cloud:postgres", True, "not used by this install")
    else:
        # Back Up Now queues the dump beside the backup.
        _missing_copy(res, "cloud:postgres", "no Postgres dump in the encrypted cloud copy",
                      copy_window.pg_dump_copying(0))

    from kazma_core.backup.wal_archive import archive_set_up

    if archive_set_up():
        _check_cloud_wal(repo, password, scratch, res)


def _wal_gaps(names: set[str], start: str, newest: str) -> int | None:
    """How many segments are missing between *start* and *newest* on
    *start*'s timeline (``TTTTTTTT`` + log + segment, eight hex digits each),
    or None when it cannot be told. The segments per log are read from the
    names (a log that ended shows its last one: 256 at Postgres's default
    16 MB), so another segment size is no false alarm; with a single log in
    view the numbers must simply run on."""
    timeline = start[:8]
    on_line = sorted(n for n in names if n[:8] == timeline and start <= n <= newest)
    if not on_line or on_line[0] != start:
        return None
    pairs = [(int(n[8:16], 16), int(n[16:24], 16)) for n in on_line]
    last_log = pairs[-1][0]
    ended = [seg for log, seg in pairs if log < last_log]
    per_log = max(ended) + 1 if ended else None
    if per_log is None:
        if len({log for log, _ in pairs}) > 1:
            return None
        return (pairs[-1][1] - pairs[0][1] + 1) - len(pairs)
    first, last = pairs[0][0] * per_log + pairs[0][1], last_log * per_log + pairs[-1][1]
    return (last - first + 1) - len(pairs)


def _check_cloud_wal(repo: str, password: str, scratch: Path, res: DrillResult) -> None:
    """Read the WAL archive's copy back from the bucket.

    The newest ``pgwal`` snapshot is listed (its tree, not its data): it must
    hold a finished base backup and every segment from that base backup's
    start to the newest segment Kazma copied, with none missing. The base
    backup itself is then read back alone (``restic dump``) and laid out by
    ``wal_archive.restore_to`` in a scratch data folder, as a point-in-time
    restore begins: its ``backup_label`` and the recovery settings must be
    there. Starting Postgres on it to replay is a step done by hand
    (disaster recovery); a snapshot that cannot be listed or read fails the
    drill, which alerts."""
    import re as _re

    from kazma_core.backup import copy_window, encrypted_cloud, restic_repo, wal_archive

    listed = restic_repo.snapshots_listed(repo, password, tag="pgwal")
    if listed is None:
        # Not read is not "on its way": a failure inside the window too.
        res.add("cloud:wal_archive", False, "the WAL archive's copy could not be listed")
        return
    snap = restic_repo.newest_of(listed)
    if snap is None:
        _missing_copy(res, "cloud:wal_archive", "the WAL archive's copy is not there",
                      copy_window.wal_copying())
        return
    files = restic_repo.list_files(repo, password, str(snap.get("id") or ""))
    if files is None:
        res.add("cloud:wal_archive", False, "the WAL archive's copy could not be listed")
        return
    segments = {str(f.get("name") or "") for f in files if _re.fullmatch(r"[0-9A-F]{24}", str(f.get("name") or ""))}
    bases = {Path(str(f["path"])).parent.name: str(f["path"]) for f in files
             if f.get("name") == "base.tar.gz" and Path(str(f["path"])).parent.name.isdigit()}
    if not bases:
        res.add("cloud:wal_archive", False, "no base backup in the WAL archive's copy")
        return
    copied = encrypted_cloud.last_record(encrypted_cloud.WAL_COPY_KEY) or {}
    newest_copied = str(copied.get("segment") or "") if copied.get("ok") else ""
    if newest_copied and newest_copied not in segments:
        res.add("cloud:wal_archive", False, f"the newest segment Kazma copied ({newest_copied}) is not in it")
        return
    res.add("cloud:wal_archive", True, f"{len(segments)} segment(s), {len(bases)} base backup(s)")

    newest_base = max(bases, key=int)
    base_dir = scratch / "wal-base" / newest_base
    base_dir.mkdir(parents=True)
    got = restic_repo.dump_file(repo, password, str(snap["id"]), bases[newest_base], base_dir / "base.tar.gz")
    if not got.ok:
        res.add("cloud:wal_base", False, (got.error or "the base backup could not be read back")[:200])
        return
    start = wal_archive._start_segment(base_dir)
    if start is None:
        res.add("cloud:wal_base", False, f"base backup {newest_base} has no readable backup_label")
        return
    missing = _wal_gaps(segments, start, max(segments) if segments else start)
    if start not in segments or missing:
        res.add("cloud:wal_base", False, f"base backup {newest_base} needs the segments from {start}: "
                + (f"{missing} missing" if missing else f"{start} is not in the copy"))
        return
    res.add("cloud:wal_base", True, f"base backup {newest_base} starts at {start}; "
            + ("no segment missing" if missing == 0 else "the segments' numbering could not be followed"))
    restored_pg = scratch / "wal-restore"
    try:
        wal_archive.restore_to(time.strftime("%Y-%m-%d %H:%M:%S"), restored_pg, scratch / "wal-archive", base=base_dir,
                               os_name="windows" if os.name == "nt" else "posix")
    except (OSError, ValueError, tarfile.TarError) as exc:
        res.add("cloud:wal_restore", False, f"the base backup could not be laid out: {type(exc).__name__}")
        return
    laid = (restored_pg / "backup_label").is_file() and (restored_pg / "recovery.signal").is_file()
    res.add("cloud:wal_restore", laid, "laid out as a point-in-time restore begins (Postgres is started by hand)"
            if laid else "the restore's layout is missing backup_label or recovery.signal")


#: One drill of the encrypted cloud copy at a time, in this process.
_CLOUD_DRILL_LOCK = threading.Lock()
#: The drill's scratch folders, in the system's temp folder.
_DRILL_PREFIX = "kazma-cloud-drill-"
#: A scratch folder older than this is a drill a stop cut short: removed.
_DRILL_LEFTOVER_S = 12 * 3600


def sweep_drill_leftovers(now: float | None = None) -> int:
    """Remove the scratch folders of drills that never finished (a reload
    during one leaves a whole restored backup, its vault and ``.env``
    included, in the temp folder). Run at every drill's start and by the
    nightly restic maintenance. Returns how many went."""
    from kazma_core.backup.restore import _force_rmtree

    now = time.time() if now is None else now
    gone = 0
    for folder in Path(tempfile.gettempdir()).glob(f"{_DRILL_PREFIX}*"):
        try:
            old = folder.is_dir() and now - folder.stat().st_mtime > _DRILL_LEFTOVER_S
        except OSError:
            continue
        if old:
            _force_rmtree(folder)
            gone += not folder.exists()
    if gone:
        logger.info("[restore-drill] removed %d scratch folder(s) of drills that did not finish", gone)
    return gone


def cloud_drill_running() -> bool:
    """Is a drill of the encrypted cloud copy running in this server now?
    (The kept record's ``running`` can outlive a stop; this cannot.)"""
    return _CLOUD_DRILL_LOCK.locked()


def run_cloud_drill(*, record: bool = True) -> DrillResult:
    """Prove the encrypted cloud copy restores: its newest backup restored
    from the bucket into a scratch folder and checked as the daily drill
    checks a backup here (``cloud:`` checks), its Postgres dump read
    (``pg_restore --list``), the WAL archive's copy there when this install
    has one, and the copy current (the newest complete backup here is in it).

    Never touches the live data. The scratch folder holds a whole backup
    (vault and ``.env`` included, restricted to this account) and is removed
    at the end. Weekly in the deep drill, and on Settings -> Backup ->
    Encrypted cloud copy -> Prove a restore. *record* keeps the verdict for
    the page (``encrypted_cloud.DRILL_KEY``)."""
    from kazma_core.backup.restore import _force_rmtree

    res = DrillResult(backup_dir="(encrypted cloud copy)")
    if not _CLOUD_DRILL_LOCK.acquire(blocking=False):
        # One at a time (a page's second click, the weekly drill at the same
        # moment): the running one keeps the verdict.
        res.add("cloud:drill", None, "a drill of the encrypted cloud copy is already running")
        return res
    started = time.time()
    if record:
        _keep_cloud_drill({"at": started, "running": True})
    sweep_drill_leftovers(started)
    scratch = Path(tempfile.mkdtemp(prefix=_DRILL_PREFIX))
    try:
        from kazma_core.security.file_access import restrict_to_owner

        # Restricted before anything is in it: what is restored there (the
        # vault, the .env) inherits this account alone (AGENTS.md section 67).
        if restrict_to_owner(scratch):
            _cloud_drill(res, scratch)
        else:
            res.add("cloud:scratch", False, "the scratch folder could not be made readable by this account "
                                            "only; nothing was restored into it")
    except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        # The verdict is kept and said whatever stopped it: a file, a
        # database copy or a process that failed (restic's own runs answer).
        logger.warning("[restore-drill] the encrypted cloud copy's drill raised", exc_info=True)
        res.add("cloud:drill", False, f"the drill raised {type(exc).__name__}")
    finally:
        _force_rmtree(scratch)
        _CLOUD_DRILL_LOCK.release()
        if record:
            _keep_cloud_drill({
                "at": started, "finished_at": time.time(), "running": False,
                "verdict": res.verdict, "summary": res.summary()[:600],
                "failed": [c["check"] for c in res.failures][:12],
                # The page says "still being copied" for these, not a failure.
                "copying": [c["check"] for c in res.copying][:12],
                "only_copying": res.only_copying,
            })
    logger.info("[restore-drill] encrypted cloud copy: %s", res.summary())
    return res


def _keep_cloud_drill(value: dict[str, Any]) -> None:
    from kazma_core.backup.encrypted_cloud import DRILL_KEY
    from kazma_core.db.pg_helpers import store_errors

    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(DRILL_KEY, value, category="backup")
    except store_errors():
        logger.warning("[restore-drill] the encrypted cloud copy's drill result could not be kept", exc_info=True)


#: Weekly. The cheap checks run daily; these read gigabytes.
DEEP_DRILL_INTERVAL_HOURS = 168.0
_DEEP_LAST_RUN_KEY = "backup.restore_drill.last_deep_run"
_DEEP_PG_TIMEOUT_S = 3600
#: Each pass verifies a slice; twenty weeks covers the repository.
_DEEP_RESTIC_SUBSET = "5%"


def _last_deep_drill_run() -> float:
    """Epoch seconds of the last completed deep drill, or 0.0."""
    try:
        from kazma_core.config_store import get_config_store

        return float(get_config_store().get(_DEEP_LAST_RUN_KEY, 0) or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def deep_drill_is_due(now: float | None = None) -> bool:
    """True when no DEEP drill has completed within its interval."""
    stamp = time.time() if now is None else now
    last = _last_deep_drill_run()
    if last <= 0:
        return True
    return (stamp - last) >= DEEP_DRILL_INTERVAL_HOURS * 3600


def _record_deep_run(when: float) -> None:
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(_DEEP_LAST_RUN_KEY, float(when), category="backup")
    except Exception:  # noqa: BLE001
        logger.debug("[restore-drill] could not record deep run time", exc_info=True)


def run_deep_drill(pg_dump: str | Path | None = None) -> DrillResult:
    """The expensive half: prove the bytes read back, not just that they parse.

    Everything the daily drill does is necessary and none of it is sufficient.
    A dump whose TOC lists, a repository whose structure checks, and an S3
    object whose upload returned 200 can all be true of a backup that restores
    nothing. This reads the data.
    """
    res = DrillResult(backup_dir="(deep)")
    dump = Path(pg_dump) if pg_dump else _latest_pg_dump()
    if dump is None:
        try:
            from kazma_core.db.pg_backup import pg_backup_enabled

            if pg_backup_enabled():
                res.add(
                    "postgres:data", False,
                    "Postgres is the backend but no dump was found",
                )
        except Exception:  # noqa: BLE001
            logger.debug("[restore-drill] pg_backup_enabled check failed", exc_info=True)
            res.add("postgres:configuration", None, "could not determine whether PostgreSQL verification is required")
    else:
        _check_pg_data_section(dump, res)
        # Reading every block is not restoring. The rehearsal restores into a
        # scratch database -- opt-in, off by default, see restore_rehearsal.py.
        # Only worth doing on an archive that just read back cleanly.
        from kazma_core.backup.restore_rehearsal import rehearsal_enabled, rehearse_pg_restore

        if res.checks and res.checks[-1]["status"] == "passed" and rehearsal_enabled():
            from kazma_core.db.backend import get_database_url

            dsn = get_database_url()
            if dsn:
                rehearse_pg_restore(dump, dsn, res)
    _check_restic_data(res)
    # The encrypted cloud copy, restored from the bucket and checked: the
    # copy that leaves the machine is proven by reading it back whole
    # (Settings -> Backup -> Prove a restore runs the same).
    from kazma_core.backup.encrypted_cloud import repo_for_backup

    if repo_for_backup():
        _merge(res, run_cloud_drill(), "")

    try:
        from kazma_core.backup.universal import _universal_dir, latest_universal_backup

        latest = latest_universal_backup() or {}
        name = str(latest.get("dir") or latest.get("path") or "")
        if name:
            d = Path(name)
            if not d.is_dir():
                d = _universal_dir() / name
            if d.is_dir():
                _check_offsite_object(d, res)
    except Exception:  # noqa: BLE001
        logger.debug("[restore-drill] offsite check skipped", exc_info=True)
        res.add("offsite:configuration", None, "could not determine the offsite verification target")
    return res


def _latest_pg_dump() -> Path | None:
    """The newest Postgres dump, or None if there genuinely is not one.

    This imported ``_dump_dir``, which does not exist in ``pg_backup`` -- the
    accessor is ``pg_backup_dir``. The bare ``except`` turned that
    AttributeError into None, ``run_drill`` passed ``pg_dump=None``, and
    ``_check_pg_dump`` was never called. So the drill verified 25 SQLite
    databases and silently skipped the 1.67 GB main database, reporting
    "29/29 checks passed" while never looking at it.

    The failure is worth naming: a broad except around an import turns a code
    defect into an absence, and an absence into a clean bill of health.
    """
    try:
        from kazma_core.db.pg_backup import pg_backup_dir

        dumps = sorted(
            (f for f in Path(pg_backup_dir()).glob("pg_shared_*.dump") if f.is_file()),
            key=lambda f: f.stat().st_mtime,
        )
        return dumps[-1] if dumps else None
    except Exception:  # noqa: BLE001
        logger.warning("[restore-drill] could not locate the Postgres dumps",
                       exc_info=True)
        return None


def run_drill(backup_dir: str | Path | None = None) -> DrillResult:
    """Verify the newest universal backup, or the one given."""
    in_flight, copying = "", ""
    if backup_dir is None:
        from kazma_core.backup.universal import latest_universal_backup

        latest = latest_universal_backup()
        if not latest:
            res = DrillResult(backup_dir="")
            res.add("backup:exists", False, "no universal backups found")
            return res
        if latest.get("incomplete"):
            # No manifest yet: the backup may still be writing it (the
            # manifest is its last file). While it is, the newest finished
            # backup is the one to prove; once it is not, a backup with no
            # manifest is the failure it always was.
            from kazma_core.backup import copy_window
            from kazma_core.backup.universal import list_universal_backups

            name = str(latest.get("dir") or "")
            copying = copy_window.universal_copying(int(name) if name.isdigit() else 0)
            if copying:
                in_flight = name
                latest = next((b for b in list_universal_backups() if not b.get("incomplete")), None)
                if latest is None:
                    res = DrillResult(backup_dir=name)
                    _missing_copy(res, "backup:newest", f"backup {name} has no manifest", copying)
                    return res
        backup_dir = latest.get("path") or latest.get("dir") or ""
        # list_universal_backups() reports "dir" as the directory NAME, not a
        # path, so this resolved to a bare timestamp and every drill failed at
        # its first check with "not a directory". Nothing caught it because
        # nothing ever ran the drill -- it was referenced only by the
        # resilience manifest, which documented it as a working mechanism.
        if backup_dir and not Path(backup_dir).is_dir():
            from kazma_core.backup.universal import _universal_dir

            resolved = _universal_dir() / str(backup_dir)
            if resolved.is_dir():
                backup_dir = resolved

    pg_dump = _latest_pg_dump()
    res = verify_backup(backup_dir, pg_dump=pg_dump)
    if in_flight:
        _missing_copy(res, "backup:newest", f"backup {in_flight} has no manifest", copying)

    # A missing dump is only "nothing to check" on a SQLite install. Where
    # Postgres IS the backend, no dump means the main database is in no
    # backup at all -- which must fail loudly rather than pass by omission.
    if pg_dump is None:
        try:
            from kazma_core.db.pg_backup import pg_backup_enabled

            if pg_backup_enabled():
                res.add(
                    "postgres:dump", False,
                    "Postgres is the backend but no dump was found -- the main "
                    "database is not in this backup",
                )
        except Exception:  # noqa: BLE001
            logger.debug("[restore-drill] pg_backup_enabled check failed",
                         exc_info=True)
            res.add("postgres:configuration", None, "could not determine whether PostgreSQL verification is required")
    return res


#: Daily. The weekly cadence was not the problem -- never running was. A
#: restore that has silently stopped being possible should be found in a day,
#: and these checks are cheap enough to afford it.
DRILL_INTERVAL_HOURS = 24.0

#: Where the last completed run is remembered, so the cadence survives a
#: restart.
_LAST_RUN_KEY = "backup.restore_drill.last_run"

#: A short settle after boot, then run if one is due. Not zero -- a drill
#: firing during startup competes with the work an operator is waiting on.
_DRILL_FIRST_DELAY_SECONDS = 300.0


def _last_drill_run() -> float:
    """Epoch seconds of the last completed drill, or 0.0."""
    try:
        from kazma_core.config_store import get_config_store

        return float(get_config_store().get(_LAST_RUN_KEY, 0) or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def _record_drill_run(when: float) -> None:
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(_LAST_RUN_KEY, float(when), category="backup")
    except Exception:  # noqa: BLE001
        logger.debug("[restore-drill] could not record run time", exc_info=True)


def _seconds_until_a_drill_is_due(now: float | None = None) -> float:
    """Time until the daily or the weekly deep drill falls due (at least a
    minute; a minute when either has never run)."""
    stamp = time.time() if now is None else now
    waits = []
    for last, hours in (
        (_last_drill_run(), DRILL_INTERVAL_HOURS),
        (_last_deep_drill_run(), DEEP_DRILL_INTERVAL_HOURS),
    ):
        waits.append(hours * 3600 - (stamp - last) if last > 0 else 0.0)
    return max(60.0, min(waits))


def drill_is_due(now: float | None = None) -> bool:
    """True when no drill has completed within the interval.

    The cadence is measured from the LAST RUN, not from process start. It used
    to sleep a full interval before its first run, so on a host restarting more
    often than the interval it never fired at all -- 34 scheduler starts and
    zero results across three days of live logs, while the module's own
    docstring warned that a mechanism nobody runs asserts a property nobody has
    measured.
    """
    stamp = time.time() if now is None else now
    last = _last_drill_run()
    if last <= 0:
        return True
    return (stamp - last) >= DRILL_INTERVAL_HOURS * 3600


async def drill_scheduler() -> None:
    """Run the drill daily, counting from the last run rather than from boot.

    This module could verify a backup from the day it was written. Nothing
    called it: its only non-test reference was the resilience manifest, which
    listed it as a mechanism that protects the system. So the manifest
    asserted a property that was never once measured -- the same shape as the
    hardcoded ``{"ok": True}`` Postgres entry, and as the offsite remote that
    reported healthy while refusing every write.

    Waits a few minutes after boot rather than a full interval: long enough
    that a drill does not compete with the work an operator is waiting on,
    short enough that a host restarting daily still gets one.
    """
    import asyncio

    from kazma_core.db import availability
    from kazma_core.shutdown import sleep_or_shutdown

    first = True
    while True:
        try:
            if first:
                if await sleep_or_shutdown(_DRILL_FIRST_DELAY_SECONDS):
                    return
                first = False
            else:
                # A stamp read during an outage answers "never ran": the
                # drill would run again the moment the database came back.
                if await availability.wait_while_away():
                    return
                # Until the next drill (daily or deep) is due -- not a whole
                # interval: after a boot that found the last drill 23 hours
                # old, that was 24 more hours (2026-09-28).
                if await sleep_or_shutdown(await asyncio.to_thread(_seconds_until_a_drill_is_due)):
                    return
            if await availability.wait_while_away():
                return
            # The weekly deep tier first: if it is due, the daily checks it
            # supersedes run anyway below.
            # The drill stamps are settings reads and writes (audit 2026-10-26 AUD-111).
            if await asyncio.to_thread(deep_drill_is_due):
                deep = await asyncio.to_thread(run_deep_drill)
                await asyncio.to_thread(_record_deep_run, _stamp_after(deep, time.time(), DEEP_DRILL_INTERVAL_HOURS))
                # The alert sends a message: off the loop too.
                await asyncio.to_thread(_report, deep, "deep: ")

            if not await asyncio.to_thread(drill_is_due):
                continue
            res = await asyncio.to_thread(run_drill)
            await asyncio.to_thread(_record_drill_run, _stamp_after(res, time.time(), DRILL_INTERVAL_HOURS))
            await asyncio.to_thread(_report, res, "")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 -- a failed drill must not
            # kill the cadence; the next one still fires.
            logger.warning("[restore-drill] scheduler iteration failed: %s", exc)
            if await sleep_or_shutdown(300):
                return


def _stamp_after(res: DrillResult, now: float, interval_hours: float) -> float:
    """The run time a drill keeps for its cadence. A drill that found only
    copies still on their way (:attr:`DrillResult.only_copying`) proved
    nothing about them: it is kept as run early enough to fall due again
    once their window has passed (``copy_window.COPY_GRACE_S``), when a
    copy that never arrived is a failure and alerts."""
    if not res.only_copying:
        return now
    from kazma_core.backup.copy_window import COPY_GRACE_S

    return now - interval_hours * 3600 + COPY_GRACE_S


def _report(res: DrillResult, label: str) -> None:
    """Say a scheduled drill's verdict: INFO when it passed, and when all it
    could not verify is still being copied (nobody is alerted for a copy on
    its way); ERROR and an alert otherwise."""
    if res.ok:
        # Logged on success on purpose: a mechanism that speaks only
        # when it breaks cannot be told from one that never runs.
        logger.info("[restore-drill] %s%s", label, res.summary())
    elif res.only_copying:
        logger.info("[restore-drill] %s%s; still being copied, so the drill runs again once the copy "
                    "has had time to arrive", label, res.summary())
    else:
        logger.error("[restore-drill] %s%s", label, res.summary())
        _alert_failure(res)


def _alert_failure(res: DrillResult) -> None:
    """Report failed evidence separately from incomplete verification. A
    copy still on its way is neither, and is not listed."""
    try:
        from kazma_core.observability.ops_alerts import alert

        failed = ", ".join(
            f"{c['check']}" + (f" ({c['detail']})" if c["detail"] else "")
            for c in (res.failures + [u for u in res.unverified if not u.get("copying")])[:4]
        )
        incomplete = res.verdict == "UNVERIFIED"
        alert(
            "backup.restore_drill_unverified" if incomplete else "backup.restore_drill_failed",
            "Backup verification is incomplete." if incomplete else "Backup verification failed.",
            f"{res.summary()}. Checks requiring attention: {failed}.",
            severity="warning" if incomplete else "critical",
        )
    except Exception:  # noqa: BLE001
        logger.debug("[restore-drill] could not raise the alert", exc_info=True)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Verify a Kazma backup is readable.")
    ap.add_argument("--backup", default=None,
                    help="backup directory (default: the newest one)")
    ap.add_argument("--deep", action="store_true",
                    help="run the weekly deep drill now instead: read every data "
                         "block of the newest Postgres dump, and -- when "
                         "backups.pg.restore_rehearsal / KAZMA_PG_RESTORE_REHEARSAL=1 "
                         "is on -- restore it into a scratch database, check it, "
                         "drop it")
    ap.add_argument("--cloud", action="store_true",
                    help="prove the encrypted cloud copy instead: restore its newest backup "
                         "from the bucket into a scratch folder and check it (Settings -> "
                         "Backup -> Encrypted cloud copy -> Prove a restore)")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[logging.StreamHandler(sys.__stderr__)])
    # The deep drill otherwise only runs on its weekly cadence, so switching
    # the restore rehearsal on had no way to be seen working until then.
    res = run_cloud_drill() if args.cloud else run_deep_drill() if args.deep else run_drill(args.backup)
    for c in res.checks:
        mark = c["status"].upper()
        detail = f" -- {c['detail']}" if c["detail"] else ""
        print(f"  [{mark}] {c['check']}{detail}")
    print(res.summary())
    return 0 if res.ok else 2 if res.verdict == "UNVERIFIED" else 1


if __name__ == "__main__":
    from kazma_core.env_files import load_env_files

    load_env_files()
    raise SystemExit(main())
