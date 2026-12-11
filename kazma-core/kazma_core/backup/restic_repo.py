"""Deduplicated, encrypted snapshots with a restore that someone else tests.

Step 2 of the backup plan. The existing dump layer stays exactly as it is:
restic snapshots files and has no idea a WAL-mode SQLite database needs the
Online Backup API or that Postgres needs pg_dump. The two layers do
different jobs, and only one of them was missing.

What this replaces is everything around the dumps -- storage, retention,
encryption and recovery:

* 43 GB of near-identical full copies become one deduplicated repository
* the archive is encrypted, so KAZMA_SECRET stops travelling to Google
  Drive in the clear
* retention becomes real grandfather-father-son instead of "last 30 copies"
* and there is finally a ``restore``, which is the half that was never
  written

The passphrase
--------------
It is deliberately NOT ``KAZMA_SECRET``. The whole reason the current
archive ships secrets in plaintext is that the vault key and the thing it
protects travel together; reusing it here would rebuild that circularity
with extra steps.

It is also never generated silently. A passphrase that exists only on the
machine being backed up is not protection -- it is a second copy of the
same single point of failure, and the operator discovers this at exactly
the wrong moment. ``ensure_password`` will create one, but it says loudly
that it must be copied somewhere else, and ``password_is_offsite_ack``
stays False until the operator confirms they have.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "ResticResult",
    "restic_available",
    "repo_paths",
    "password_file",
    "ensure_password",
    "init_repo",
    "backup",
    "forget_prune",
    "check",
    "snapshots",
    "restore",
    "KEEP_POLICY",
]

# Grandfather-father-son. A day of hourlies covers "I broke it an hour ago",
# a month of dailies covers "it broke and nobody noticed for weeks" (30, not
# 7: on 2026-09-23, 69 chat memories emptied between 08-30 and 09-21 were
# recoverable only from a 3-week-old snapshot; the operator chose 30), two
# months of weeklies
# covers "this has been wrong for a while", and a year of monthlies covers
# the slow corruption nobody noticed. Retention by COUNT -- what the system
# did before this -- gives you none of those guarantees: thirty backups is
# thirty days or thirty hours depending on how often the loop happened to run.
#
# --keep-hourly exists because the backup loop moved to 6-hourly. Without it
# this policy keeps ONE snapshot per day, so every intra-day run would be
# deleted by the next `forget --prune` and the extra frequency would buy
# nothing that survived maintenance. Frequency and retention are one
# decision; changing either alone is how you get a backup schedule that
# quietly does not do what its interval says.
KEEP_POLICY: tuple[str, ...] = (
    "--keep-hourly", "24",
    "--keep-daily", "30",
    "--keep-weekly", "8",
    "--keep-monthly", "12",
)

# restic writes progress to stderr and can run for a while on first ingest.
_TIMEOUT_S = 3600

# One restic run per repository at a time. The universal backup's snapshot
# and the maintenance task's `forget --prune` / `check` are separate queue
# tasks and ran side by side: `forget` and `check` lock the repository
# exclusively, so whichever came second failed with "repository is already
# locked" -- a skipped offsite snapshot on 2026-09-28 04:07, a skipped remote
# forget on 2026-09-29 22:21. Within Kazma the lock orders them; a restic
# started elsewhere (by hand, another machine) is waited for by restic itself.
_repo_locks: dict[str, threading.Lock] = {}
_repo_locks_guard = threading.Lock()
_RETRY_LOCK = "10m"


def _repo_lock(repo: str) -> threading.Lock:
    with _repo_locks_guard:
        return _repo_locks.setdefault(repo, threading.Lock())


@dataclass
class ResticResult:
    ok: bool = False
    action: str = ""
    repo: str = ""
    stdout: str = ""
    error: str = ""
    skipped: str = ""
    #: Kazma's own stop ended the run (not a fault of the repository): said,
    #: never alerted; the next pass runs it again.
    interrupted: bool = False
    #: restic's exit code (None when it did not run): 10 is "no repository
    #: there", 12 "wrong passphrase" (restic 0.17 and later).
    returncode: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"ok": self.ok, "action": self.action}
        if self.repo:
            d["repo"] = self.repo
        if self.error:
            d["error"] = self.error[:400]
        if self.interrupted:
            d["interrupted"] = True
        if self.skipped:
            d["skipped"] = self.skipped
        if self.detail:
            d.update(self.detail)
        return d


def restic_available() -> bool:
    return shutil.which("restic") is not None


def _data_dir() -> Path:
    from kazma_core.paths import data_dir

    return Path(data_dir())


def password_file() -> Path:
    """Where the repository passphrase lives on this machine.

    Project-local (``<install>/.kazma``), because that is the rule this
    project documents in paths.py -- state travels with the install -- and
    because the alternative actively bit us. It was written to
    ``~/.kazma``, and ``migrate_legacy_user_home`` tells operators in a
    warning that that directory is "safe to archive/delete" once the
    project home exists. On 2026-08-29 it went, and every encrypted
    snapshot became unreadable while backups carried on reporting success.

    An existing legacy file still wins, so an install that already has one
    keeps working until it is moved deliberately. ``.kazma/`` is
    gitignored, so the passphrase cannot be committed from here.

    It still belongs in a password manager as well: this is where the
    software looks, not where the only copy should live.
    """
    legacy = Path(os.path.expanduser("~")) / ".kazma" / "restic.pass"
    try:
        # Non-EMPTY only: a stray zero-byte file is not state worth
        # honouring, and pinning to it would send the operator's passphrase
        # to the directory this move exists to get out of.
        if legacy.is_file() and legacy.stat().st_size > 0:
            return legacy
    except OSError:
        pass
    try:
        from kazma_core.paths import user_home

        return Path(user_home()) / "restic.pass"
    except Exception:  # noqa: BLE001
        return legacy


def repo_paths() -> dict[str, str]:
    """Local and offsite repository locations.

    Two independent destinations, and the offsite one goes through rclone
    so it carries its own credential. Coupling the offsite copy to Kazma's
    Google token is what let 29 consecutive backups go local-only without
    anyone noticing.
    """
    local = str(_data_dir() / "backups" / "restic")
    remote = ""
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        configured = str(store.get("backups.restic.remote") or "").strip()
        if configured:
            remote = configured
        else:
            rc = str(store.get("backups.offsite.rclone_remote") or "").strip()
            if rc:
                remote = f"rclone:{rc.rstrip('/')}/restic"
    except Exception:  # noqa: BLE001
        logger.debug("[restic] repo config read failed", exc_info=True)
    out = {"local": local, "remote": remote}
    # The folder the owner chose (Settings → Backup: another drive, a USB
    # disk), while it is there (backup.folder_copy; a missing one is said by
    # note_presence, never a failed copy).
    from kazma_core.backup.folder_copy import repo_for_backup

    folder = repo_for_backup()
    if folder:
        out["folder"] = folder
    # The encrypted cloud copy in the S3 card's bucket (Settings → Backup:
    # Encrypted cloud copy), while it is switched on and has a bucket
    # (backup.encrypted_cloud; a switch with nowhere to go is said by the
    # universal backup).
    from kazma_core.backup import encrypted_cloud

    cloud = encrypted_cloud.repo_for_backup()
    if cloud:
        out["cloud"] = cloud
    return out


def configured_repos() -> dict[str, str]:
    """The repositories a backup is copied into: the offsite one when it is
    set, the backup folder and the encrypted cloud copy while they are on,
    and the local one once restic is set up here (its repository exists, or
    a passphrase does).

    The local path alone is a default, not a choice. On a fresh install
    nobody has set restic up, and a copy that cannot be made there is no
    failure: on the drill VM (2026-11-06) every Postgres dump's copy failed
    three times and was left as a failed task, with nothing to fix. A
    repository that vanished while its passphrase stayed still counts, so
    its copies fail and alert.
    """
    paths = repo_paths()
    out: dict[str, str] = {}
    local = paths.get("local") or ""
    if local and ((Path(local) / "config").is_file() or ensure_password()[0]):
        out["local"] = local
    for name in ("remote", "folder", "cloud"):
        if paths.get(name):
            out[name] = paths[name]
    return out


def ensure_password(*, create: bool = False) -> tuple[str, bool]:
    """Return ``(passphrase, was_created)``. Never generates unless asked.

    A missing passphrase is an error, not something to paper over: silently
    generating one would produce a repository whose only key sits on the
    disk it is meant to survive.
    """
    env = os.environ.get("KAZMA_RESTIC_PASSWORD", "").strip()
    if env:
        return env, False

    path = password_file()
    if path.is_file():
        return path.read_text(encoding="utf-8").strip(), False

    if not create:
        return "", False

    import secrets

    from kazma_core.security.file_access import restrict_to_owner

    secret = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Empty, restricted to this account, THEN written: chmod 0600 after the
    # write did nothing on Windows, where the file kept the folder's readers
    # (2026-11-14; the .env writer's order, env_files.persist_generated_secret).
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    if not restrict_to_owner(path):
        logger.warning("[restic] could not restrict %s to this account; the passphrase "
                       "is kept there anyway (without it no backup can be read)", path)
    path.write_text(secret, encoding="utf-8")
    logger.critical(
        "[restic] A NEW repository passphrase was generated at %s. "
        "COPY IT SOMEWHERE THAT IS NOT THIS MACHINE. Without it every "
        "encrypted backup is unrecoverable, and a key stored only on the "
        "disk it protects is not a backup strategy.",
        path,
    )
    return secret, True


#: The owner's answer that a copy of the passphrase is kept off this machine
#: (Settings -> Backup -> Encrypted cloud copy): the encrypted cloud copy is
#: switched on only with it (``encrypted_cloud.switch_on_problem``).
PASSWORD_OFFSITE_ACK_KEY = "backups.restic.password_offsite_ack"


def password_is_offsite_ack() -> bool:
    """Has the operator confirmed the passphrase is stored off this machine?"""
    try:
        from kazma_core.config_store import get_config_store

        return bool(get_config_store().get(PASSWORD_OFFSITE_ACK_KEY))
    except Exception:  # noqa: BLE001
        return False


# A remote that can be read but not written is the worst shape a backup
# destination can take, because every check that only reads says it is
# fine. A Google service account is exactly that: it has no Drive storage
# quota of its own, so it lists a shared folder in milliseconds and fails
# every upload with 403 storageQuotaExceeded. restic writes a lock file
# before it will even LIST snapshots, so on such a remote `restic
# snapshots` does not fail -- it retries with exponential backoff for
# fifteen minutes and reads as a hang. Two 600-second probes were spent
# proving that before the cause was visible.
#
# So prove the remote is writable first, cheaply, and say so plainly.
_WRITE_PROBE_TTL_S = 300.0
_write_probe_cache: dict[str, tuple[float, bool, str]] = {}


#: The probe writes and deletes one object under ``locks/``. That prefix is
#: chosen deliberately: an append-only backup key must still be allowed to
#: delete locks -- restic writes one at the start of every run and removes it
#: at the end -- so probing there exercises exactly the permission the policy
#: is meant to grant, and leaves nothing behind when it succeeds.
_S3_PROBE_PREFIX = "locks"


def _parse_s3_repo(repo: str) -> tuple[str, str, str] | None:
    """Split a restic ``s3:`` URL into (endpoint, bucket, key prefix)."""
    rest = repo[len("s3:"):]
    if rest.startswith(("http://", "https://")):
        scheme, _, tail = rest.partition("://")
    else:
        scheme, tail = "https", rest
    host, _, path = tail.partition("/")
    parts = [seg for seg in path.split("/") if seg]
    if not host or not parts:
        return None
    return f"{scheme}://{host}", parts[0], "/".join(parts[1:])


def _sigv4_request(
    method: str, endpoint: str, bucket: str, key: str, payload: bytes, timeout: float,
    creds: dict[str, str] | None = None,
) -> tuple[int, str]:
    """One path-style S3 call signed with SigV4. Returns (status, detail).

    Deliberately hand-rolled against the standard library rather than pulling
    in boto3: the point of this function is to run when the backup path is
    already suspect, so it should not depend on anything that path does not
    already need.

    *creds* (``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY``,
    ``AWS_DEFAULT_REGION``) are the encrypted cloud copy's, from the vault
    (``encrypted_cloud.restic_env``); without them, the server's environment
    (a ``backups.restic.remote`` of ``s3:``).
    """
    import datetime
    import hashlib
    import hmac
    import urllib.error
    import urllib.parse
    import urllib.request

    source = creds if creds is not None else os.environ
    access = source.get("AWS_ACCESS_KEY_ID", "")
    secret = source.get("AWS_SECRET_ACCESS_KEY", "")
    token = source.get("AWS_SESSION_TOKEN", "")
    if not access or not secret:
        return 0, "no AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY in the environment"
    # R2 wants "auto"; B2 and AWS supply a real region. Either signs fine.
    region = source.get("AWS_DEFAULT_REGION") or source.get("AWS_REGION") or "auto"

    host = urllib.parse.urlsplit(endpoint).netloc
    now = datetime.datetime.now(datetime.UTC)
    amzdate = now.strftime("%Y%m%dT%H%M%SZ")
    datestamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()

    canonical_uri = "/" + urllib.parse.quote(f"{bucket}/{key}", safe="/~")
    headers = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amzdate,
    }
    if token:
        headers["x-amz-security-token"] = token
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    # Fields: method, URI, query (empty), headers, signed-header list, digest.
    canonical_request = "\n".join(
        [
            method,
            canonical_uri,
            "",
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    scope = f"{datestamp}/{region}/s3/aws4_request"
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amzdate,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )

    def _sign(key_bytes: bytes, msg: str) -> bytes:
        return hmac.new(key_bytes, msg.encode(), hashlib.sha256).digest()

    signing_key = _sign(
        _sign(_sign(_sign(f"AWS4{secret}".encode(), datestamp), region), "s3"),
        "aws4_request",
    )
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    req = urllib.request.Request(
        f"{endpoint}{canonical_uri}", data=payload, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, ""
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:400]
        except Exception:  # noqa: BLE001
            pass
        return exc.code, f"HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:  # noqa: BLE001
        # Shown on the Backup page's Test and in the alert: a sentence, its
        # code and a reference, never the exception's own text (a host, a
        # path); the exception is logged under that reference (section 26 F).
        from kazma_core.errors import described_error

        return 0, str(described_error("The bucket did not answer", exc, level=logging.WARNING))


def _s3_writable(repo: str, creds: dict[str, str] | None = None) -> tuple[bool, str]:
    """PUT then DELETE one object under ``locks/``. Never raises."""
    parsed = _parse_s3_repo(repo)
    if parsed is None:
        return False, f"could not parse the S3 repository URL {repo!r}"
    endpoint, bucket, prefix = parsed
    key = "/".join(
        seg
        for seg in (prefix, _S3_PROBE_PREFIX, f".kazma-write-probe-{int(time.time())}")
        if seg
    )

    status, detail = _sigv4_request("PUT", endpoint, bucket, key, b"probe", 30.0, creds)
    if status not in (200, 201):
        if status in (401, 403):
            detail = (
                "the remote is READ-ONLY for this credential: the S3 key was "
                f"refused on PUT ({detail}). Offsite restic snapshots are NOT "
                "being written until this is changed."
            )
        return False, detail or f"unexpected status {status} on PUT"

    # Cleaning up is part of the test, not politeness. An append-only key that
    # cannot delete its own locks wedges restic a few runs later, and that
    # should surface here rather than at 3am.
    status, detail = _sigv4_request("DELETE", endpoint, bucket, key, b"", 30.0, creds)
    if status not in (200, 204):
        return False, (
            "writes succeed but this key cannot delete under locks/ "
            f"({detail or status}). restic writes a lock on every run and "
            "removes it at the end, so stale locks will accumulate until it "
            "refuses to back up. Grant DeleteObject on the locks/ prefix."
        )
    return True, ""


def _not_run(what: str, program: str | None, exc: BaseException) -> str:
    """Why *what* (the write probe, a restic run's action) did not run, as a
    page may show it -- the Backup page's Tests and the backup's alert show
    it -- never the exception's own text (a path, a host, an argv; AGENTS.md
    section 26 F). Kazma's own sentence when *program* timed out, is not
    installed, or Windows refused to start it (``windows_policy.REFUSAL_CODES``);
    otherwise Kazma's sentence with the failure's code and a reference
    (``errors.described_error``), the exception logged under it."""
    if program and isinstance(exc, subprocess.TimeoutExpired):
        return f"{what} did not finish: {program} did not answer within {int(exc.timeout)} s"
    # A program that did not start names no file (Windows) or itself (POSIX);
    # an output file that would not open names that file.
    started_it = getattr(exc, "filename", None) in (None, program)
    if program and started_it and isinstance(exc, FileNotFoundError):
        return f"{what} would not run: {program} is not installed"
    from kazma_core.windows_policy import REFUSAL_CODES

    if program and started_it and isinstance(exc, OSError) and getattr(exc, "winerror", None) in REFUSAL_CODES:
        return f"{what} would not run: Windows refused to start {program} (its file check or a policy)"
    from kazma_core.errors import described_error

    return str(described_error(f"{what} would not run", exc, level=logging.WARNING))


def remote_writable(repo: str, *, force: bool = False) -> tuple[bool, str]:
    """Can we actually PUT to this remote? Cached; never raises.

    A local path is writable or the backup has already failed loudly. Anything
    remote gets proved rather than assumed, because a destination that reads
    fine and refuses every write is the one shape where all the cheap checks
    lie -- which is exactly how this went unnoticed the first time.

    The reason it gives is one a page may show: Kazma's sentence, a remote's
    own answer (S3's status, rclone's error), or a failure's code and
    reference -- never an exception's own text.
    """
    from kazma_core.errors import refusal_message

    if repo.startswith("s3:"):
        now = time.time()
        hit = _write_probe_cache.get(repo)
        if hit and not force and now - hit[0] < _WRITE_PROBE_TTL_S:
            return hit[1], hit[2]
        from kazma_core.backup.encrypted_cloud import CloudCredentialsMissing, restic_env

        try:
            # The encrypted cloud copy's bucket is probed with its own key
            # from the vault; any other s3: remote with the environment's.
            creds = restic_env(repo)
            ok, detail = _s3_writable(repo) if creds is None else _s3_writable(repo, creds)
        except CloudCredentialsMissing as exc:
            ok, detail = False, refusal_message(exc)
        except Exception as exc:  # noqa: BLE001
            # The Backup page's Test and the backup's alert show this: a
            # sentence, its code and a reference, never the exception's own
            # text (a host, a path); the exception is logged under the
            # reference (section 26 F, the CodeQL triage of 2026-12-06).
            ok, detail = False, _not_run("The write probe", None, exc)
        _write_probe_cache[repo] = (now, ok, detail)
        return ok, detail
    if not repo.startswith("rclone:"):
        return True, ""
    remote = repo[len("rclone:"):]
    from kazma_core.backup import rclone_policy

    try:
        remote = rclone_policy.validate_remote(remote)
    except rclone_policy.RemoteRefused as exc:
        return False, refusal_message(exc)
    now = time.time()
    hit = _write_probe_cache.get(remote)
    if hit and not force and now - hit[0] < _WRITE_PROBE_TTL_S:
        return hit[1], hit[2]

    ok, detail = False, ""
    name = f".kazma-write-probe-{int(now)}"
    try:
        env = dict(os.environ)
        env.setdefault("RCLONE_RETRIES", "1")
        env.setdefault("RCLONE_LOW_LEVEL_RETRIES", "1")
        proc = subprocess.run(
            ["rclone", "rcat", "--", f"{remote.rstrip('/')}/{name}"],
            input="probe", env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=90, check=False,
        )
        ok = proc.returncode == 0
        if not ok:
            detail = _meaningful_error(proc.stderr, proc.stdout)
        else:
            subprocess.run(
                ["rclone", "deletefile", "--", f"{remote.rstrip('/')}/{name}"],
                env=env, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=90, check=False,
            )
    except Exception as exc:  # noqa: BLE001
        detail = _not_run("The write probe", "rclone", exc)

    if not ok and "storageQuotaExceeded" in detail:
        detail = (
            "the remote is READ-ONLY for this credential: Google service "
            "accounts have no Drive storage quota, so uploads fail with 403 "
            "storageQuotaExceeded even when reads succeed. Use a user OAuth "
            "remote (or a Shared Drive, which needs Workspace) instead. "
            "Offsite restic snapshots are NOT being written until this is "
            "changed."
        )
    _write_probe_cache[remote] = (now, ok, detail)
    return ok, detail



def alert_missing_password(source: str) -> bool:
    """Shout when snapshots are being skipped for want of a passphrase.

    This used to be a single INFO line, and on 2026-08-29 that is exactly
    what it looked like for four hours while every snapshot was silently
    dropped -- the backup still reported "complete", because the local
    dump had in fact been written. A missing passphrase with an existing
    repository is not a configuration note. It means new data is not being
    protected AND the history already in that repository cannot be read
    back without the key.

    A FRESH install with no repository is a different case: nothing is at
    stake yet, and alerting there would train the operator to ignore this.
    So the alert fires only when a repository actually exists.

    Returns whether an alert was raised.
    """
    try:
        local = repo_paths().get("local") or ""
        exists = bool(local) and (Path(local) / "config").is_file()
        if not exists:
            logger.info("[restic] no passphrase and no repository yet (%s)", source)
            return False

        from kazma_core.observability.ops_alerts import alert

        alert(
            "backup.restic_passphrase_missing",
            "Encrypted snapshots are being SKIPPED -- no restic passphrase.",
            (f"{source} found an existing repository at {local} but no "
             f"passphrase, so every snapshot is being dropped silently. "
             f"Restore {password_file()} from wherever you saved it, or set "
             "KAZMA_RESTIC_PASSWORD. Until then new data is unprotected and "
             "the history already in that repository cannot be decrypted."),
            severity="critical",
            cooldown_s=6 * 3600,
        )
        return True
    except Exception:  # noqa: BLE001 -- alerting must never break a backup
        logger.warning("[restic] could not raise missing-passphrase alert",
                       exc_info=True)
        return False


#: What the write probe says when the remote refused a write or a lock's
#: delete (``_s3_writable``; rclone's quota refusal): a read-only remote.
_READ_ONLY_WORDS = ("READ-ONLY", "cannot delete under locks/")


def _refused_as_read_only(why: str) -> bool:
    """Did the write probe find a read-only remote (not a missing credential
    or a remote that did not answer)?"""
    return any(words in why for words in _READ_ONLY_WORDS)


def alert_read_only_remote(repo: str, why: str) -> bool:
    """Shout when the offsite repository accepts reads but refuses writes."""
    try:
        from kazma_core.observability.ops_alerts import alert

        alert(
            "backup.restic_remote_read_only",
            "Offsite snapshots are NOT being written -- the remote is read-only.",
            f"{repo}: {why[:400]}",
            severity="critical",
            cooldown_s=6 * 3600,
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("[restic] could not raise read-only-remote alert",
                       exc_info=True)
        return False


def child_env(repo: str, password: str) -> dict[str, str]:
    """The environment restic runs with for *repo* (every restic Kazma starts
    gets it here: ``_run`` and ``restore``'s listing).

    The encrypted cloud copy's repository (``encrypted_cloud.restic_env``):
    ``tool_child_env()`` -- the server's environment without its secrets --
    plus the repository, the passphrase and the bucket's key and secret, read
    from the vault for this run. Never on a command line, never the server's
    whole environment (AGENTS.md section 26 I). Raises
    ``CloudCredentialsMissing`` when that key or secret is not there.

    Any other repository as before: the server's environment, which may
    carry an ``s3:`` remote's ``AWS_*`` keys or an rclone remote's settings.
    """
    from kazma_core.backup.encrypted_cloud import restic_env

    cloud = restic_env(repo)
    if cloud is not None:
        from kazma_core.security.child_env import tool_child_env

        return tool_child_env({**cloud, "RESTIC_REPOSITORY": repo, "RESTIC_PASSWORD": password})
    env = dict(os.environ)
    env["RESTIC_REPOSITORY"] = repo
    env["RESTIC_PASSWORD"] = password
    # Bound the rclone child restic spawns. Without this a permanently
    # failing PUT is retried until the whole operation looks hung.
    env.setdefault("RCLONE_RETRIES", "2")
    env.setdefault("RCLONE_LOW_LEVEL_RETRIES", "3")
    return env


#: ``ResticResult.skipped`` for a run that did not wait for Kazma's own run
#: on the same repository (``_run(wait=False)``): not a failure, the next
#: pass tries again.
BUSY = "another copy into this repository is running"


def _run(args: list[str], repo: str, password: str, *,
         action: str, timeout: int = _TIMEOUT_S,
         stdin: str | None = None, wait: bool = True,
         stdout_to: Path | None = None) -> ResticResult:
    """Invoke restic. Never raises; the caller is usually a backup path.

    ``wait=False``: when Kazma's own run on *repo* holds it, return at once
    with ``skipped`` = :data:`BUSY` instead of waiting (the WAL archive's
    copy, in the maintenance sweeps, must not hold them for a backup's
    upload). *stdout_to*: restic's output goes to that file as bytes (a file
    ``dump`` streams), not into the result."""
    from kazma_core.backup.encrypted_cloud import CloudCredentialsMissing

    res = ResticResult(action=action, repo=repo)
    if not restic_available():
        res.skipped = "restic is not installed"
        res.ok = True
        return res
    if not password:
        res.error = (
            "no repository passphrase. Set KAZMA_RESTIC_PASSWORD or create "
            f"{password_file()} -- refusing to guess."
        )
        return res

    writable, why = remote_writable(repo)
    if not writable:
        res.error = f"{action} skipped -- {why}"
        # Alerted by its cause, once: "read-only" only when the remote refused
        # the probe's write or its lock delete. A missing secret or a bucket
        # that does not answer is the caller's failed copy, said by the caller
        # (it was paged as a read-only remote too, two alerts for one cause).
        if _refused_as_read_only(why):
            alert_read_only_remote(repo, why)
        return res

    try:
        env = child_env(repo, password)
    except CloudCredentialsMissing as exc:
        from kazma_core.errors import refusal_message

        res.error = f"{action} skipped -- {refusal_message(exc)}"
        return res
    lock = _repo_lock(repo)
    if not lock.acquire(blocking=wait):
        res.skipped = BUSY
        return res
    try:
        if stdout_to is None:
            proc = subprocess.run(
                ["restic", "--retry-lock", _RETRY_LOCK, *args], env=env, capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=timeout, check=False, input=stdin, **_own_process_group(),
            )
        else:
            with open(stdout_to, "wb") as sink:
                proc = subprocess.run(
                    ["restic", "--retry-lock", _RETRY_LOCK, *args], env=env, stdout=sink,
                    stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=timeout, check=False,
                    **_own_process_group(),
                )
            proc.stdout = ""
            proc.stderr = (proc.stderr or b"").decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        res.error = _not_run(action, "restic", exc)
        return res
    finally:
        lock.release()

    res.stdout = proc.stdout or ""
    res.returncode = proc.returncode
    if proc.returncode != 0:
        res.error = _meaningful_error(proc.stderr, proc.stdout)
        if _kazma_is_stopping():
            res.interrupted = True
            res.error = f"{action} stopped by Kazma's own stop (it runs again at the next pass): {res.error}"
        return res
    res.ok = True
    return res


def _own_process_group() -> dict[str, Any]:
    """Start restic outside the server's process group. The guard stops the
    server with CTRL_BREAK / SIGTERM to that whole group, and restic, in it,
    quit mid-run: on 2026-11-12 a reload stopped the remote check, which was
    then reported as a repository that failed verification. Outside the group
    a run Kazma started finishes even when the server stops."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _kazma_is_stopping() -> bool:
    try:
        from kazma_core.shutdown import is_shutting_down
    except ImportError:
        return False
    return is_shutting_down()


def _restic_sentence(line: str) -> str:
    """restic's own sentence when *line* is one of its ``--json`` messages
    (``{"message_type":"exit_error","code":10,"message":"Fatal: ..."}``, an
    ``error`` with its ``error.message``): the first line of it. The raw JSON
    reached the owner's phone as the alert, cut off half way through a path
    (2026-11-20). Any other line as it is."""
    if not line.startswith("{"):
        return line
    import json

    try:
        obj = json.loads(line)
    except ValueError:
        return line
    if not isinstance(obj, dict):
        return line
    nested = obj.get("error") if isinstance(obj.get("error"), dict) else {}
    message = obj.get("message") or nested.get("message")
    if not isinstance(message, str) or not message.strip():
        return line
    return next((part.strip() for part in message.splitlines() if part.strip()), line)


def _meaningful_error(stderr: str | None, stdout: str | None) -> str:
    """Return the part of the output that actually says what went wrong.

    rclone prints a NOTICE about its shared Google client_id on EVERY
    invocation, and it lands on stderr before anything else. Taking the
    first 400 characters therefore reported the notice and truncated away
    the real error -- a failed offsite restore whose message said only that
    a client id is being retired in 2026.

    An error message that hides the error is worse than no message: it
    looks like a diagnosis and sends you somewhere else entirely.
    """
    text = ((stderr or "") + chr(10) + (stdout or "")).strip()
    if not text:
        return "failed with no output"
    lines = [
        _restic_sentence(ln.strip()) for ln in text.splitlines()
        if ln.strip() and "NOTICE:" not in ln
    ]
    if not lines:
        return text[:400]
    # Prefer lines that name a failure; fall back to the tail, which is
    # where a CLI usually puts its verdict.
    flagged = [
        ln for ln in lines
        if any(w in ln.lower() for w in ("error", "fatal", "failed", "cannot",
                                         "denied", "no such", "unable"))
    ]
    chosen = flagged or lines[-3:]
    return " | ".join(chosen)[:400]


def init_repo(repo: str, password: str) -> ResticResult:
    """Create the repository if it does not exist. Idempotent."""
    existing = _run(["cat", "config"], repo, password, action="probe", timeout=120)
    if existing.ok:
        existing.action = "init"
        existing.detail["already"] = True
        return existing
    return _run(["init"], repo, password, action="init", timeout=600)


# restic treats a lock as stale once it is older than this and its owning
# process is gone. Matching restic's own default rather than inventing one.
_STALE_LOCK_AGE_S = 30 * 60


def unlock_stale(repo: str, password: str) -> ResticResult:
    """Remove locks whose owning process is dead. Safe on a live repository.

    ``restic unlock`` without ``--remove-all`` only clears locks restic
    itself judges stale -- the owner is gone and the lock is older than its
    threshold. A lock held by a running backup is left alone, which is what
    makes this safe to run unattended.

    It matters because a killed restic leaves an EXCLUSIVE lock behind, and
    every subsequent backup then fails with "repository is already locked".
    That is worse than the orphaned temp files this codebase already grew:
    those merely wasted disk, this silently stops backing anything up while
    the schedule keeps reporting that it ran. Kazma is restarted mid-backup
    regularly, so it is a matter of time rather than bad luck.

    Observed 2026-08-29: a check killed by a shell timeout held the offsite
    repository until it was unlocked by hand.
    """
    return _run(["unlock"], repo, password, action="unlock", timeout=600)


#: One maker of the local repository at a time (see ``_local_repo_made``).
_MAKING_LOCK = threading.Lock()


def _is_local_repo(repo: str) -> bool:
    """True when *repo* is the install's own local repository
    (``repo_paths()["local"]``): never a remote, whatever its spelling."""
    local = repo_paths().get("local") or ""
    if not local or not repo:
        return False
    try:
        return Path(repo).resolve() == Path(local).resolve()
    except OSError:
        return False


def _local_repo_made(repo: str, password: str) -> ResticResult | None:
    """Make the install's local repository when restic is set up for it (a
    passphrase) and the repository itself is missing; None when there is
    nothing to make. Nothing in Kazma made it, so an install restored from a
    bundle (which carries the passphrase, never the backups) had a passphrase
    and no repository: every copy into it failed "repository does not
    exist", and the Postgres dump's copy gave up as a failed task (live
    2026-11-19). Only the local repository, on Kazma's own disk: a remote
    that is missing may be a wrong address, and is never made by itself.
    The new repository is said once (earlier local snapshots are not in it)."""
    if not _is_local_repo(repo) or (Path(repo) / "config").is_file():
        return None
    with _MAKING_LOCK:
        # Two copies at once (two retried Postgres dumps, live 2026-11-20):
        # the second waits here and finds the first one's repository.
        if (Path(repo) / "config").is_file():
            return None
        made = init_repo(repo, password)
    if made.ok and not made.detail.get("already"):
        logger.warning("[restic] the local repository %s was missing: a new one was made "
                       "(earlier local snapshots are not in it)", repo)
        from kazma_core.observability.ops_alerts import alert  # never raises

        alert("backup.restic_local_made",
              "A new local backup repository was made",
              "The local restic repository was missing (for example after a restore from "
              "a migration bundle, which carries its passphrase but not the backups), so "
              "Kazma made a new one. Local snapshots from before are not in it; the "
              "offsite copy, if set up, keeps its own.",
              severity="warn")
    return made


def _folder_repo_made(repo: str, password: str) -> ResticResult | None:
    """Make the repository in the folder the owner chose (Settings → Backup)
    on its first backup; None when *repo* is not that repository or it is
    already there. Its folder exists (``repo_paths`` lists it only then); the
    repository is new by design, so it is said at INFO, never alerted."""
    folder = repo_paths().get("folder") or ""
    try:
        same = bool(folder) and Path(repo).resolve() == Path(folder).resolve()
    except OSError:
        same = False
    if not same or (Path(repo) / "config").is_file():
        return None
    with _MAKING_LOCK:
        if (Path(repo) / "config").is_file():
            return None
        made = init_repo(repo, password)
    if made.ok and not made.detail.get("already"):
        logger.info("[restic] made the backup folder's repository %s", repo)
    return made


#: restic's exit codes (0.17 and later): no repository at the address, and a
#: passphrase that opens none of its keys.
_NO_REPOSITORY = 10
_WRONG_PASSWORD = 12


def _no_repository(res: ResticResult) -> bool:
    """restic answered that there is no repository at its address (its exit
    code, or an older restic's words)."""
    if res.returncode == _NO_REPOSITORY:
        return True
    text = (res.error or "").lower()
    return res.returncode not in (None, 0) and (
        "repository does not exist" in text or "unable to open config file" in text
        or "is there a repository at the following location" in text)


def _wrong_password(res: ResticResult) -> bool:
    text = (res.error or "").lower()
    return res.returncode == _WRONG_PASSWORD or "wrong password" in text


def _is_cloud_repo(repo: str) -> bool:
    """True when *repo* is the encrypted cloud copy's repository (its address
    from the S3 card's settings)."""
    from kazma_core.backup.encrypted_cloud import destination

    dest, _problem = destination()
    return dest is not None and repo == dest.repo


def _cloud_repo_made(repo: str, password: str) -> ResticResult:
    """Make the encrypted cloud copy's repository in the owner's bucket
    (``<bucket>/kazma-restic``): its first copy found none there. Made by
    design -- the owner switched the copy on for that bucket, and the switch
    is refused without one -- unlike a ``backups.restic.remote``, which may
    be a wrong address and is never made. Said at INFO."""
    with _MAKING_LOCK:
        made = init_repo(repo, password)
    if made.ok and not made.detail.get("already"):
        logger.info("[restic] made the encrypted cloud copy's repository %s", repo)
    return made


def backup(repo: str, password: str, paths: list[str], *,
           tags: list[str] | None = None, excludes: list[str] | None = None,
           wait: bool = True) -> ResticResult:
    """Copy *paths* into *repo*: the one function every restic backup goes
    through (AGENTS.md section 27 D2c). The install's local repository and
    the backup folder's are made first when missing; the encrypted cloud
    copy's when restic finds none there. *excludes* are restic patterns
    (``--exclude``); ``wait=False`` returns ``skipped`` = :data:`BUSY` when
    Kazma's own run holds the repository."""
    made, which = None, "local"
    if password and restic_available():
        made = _local_repo_made(repo, password)
        if made is None:
            made, which = _folder_repo_made(repo, password), "folder's"
    if made is not None and not made.ok:
        made.action = "backup"
        made.error = f"the {which} repository could not be made: {made.error}"
        return made
    args = ["backup", "--json"]
    for t in (tags or ["kazma"]):
        args += ["--tag", t]
    for pattern in (excludes or []):
        args += ["--exclude", pattern]
    args += paths
    res = _run(args, repo, password, action="backup", wait=wait)
    if not res.ok and _no_repository(res) and _is_cloud_repo(repo):
        made = _cloud_repo_made(repo, password)
        if not made.ok:
            made.action = "backup"
            made.error = f"the encrypted cloud copy's repository could not be made: {made.error}"
            return made
        res = _run(args, repo, password, action="backup", wait=wait)
    if res.ok:
        import json as _json

        for line in reversed(res.stdout.splitlines()):
            try:
                obj = _json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if obj.get("message_type") == "summary":
                res.detail.update({
                    "files_new": obj.get("files_new"),
                    "files_changed": obj.get("files_changed"),
                    "data_added": obj.get("data_added"),
                    "snapshot_id": (obj.get("snapshot_id") or "")[:8],
                })
                break
    return res


#: How ``forget`` groups snapshots before applying KEEP_POLICY to each group.
#: restic's default is ``host,paths``, and every universal backup is a new
#: ``backups/universal/<epoch>`` directory and every pg dump a new file -- so
#: each snapshot was a group of one, and a group keeps its newest snapshot.
#: Retention deleted nothing, ever: 199 snapshots, 199 groups (2026-09-23).
#: Tags name the KIND of backup (universal / pg / legacy / probe), which is
#: what the policy is meant to be applied per.
FORGET_GROUP_BY = "host,tags"


def forget_prune(repo: str, password: str,
                 policy: tuple[str, ...] = KEEP_POLICY) -> ResticResult:
    return _run(["forget", "--prune", "--group-by", FORGET_GROUP_BY, *policy],
                repo, password, action="forget")


def forget_ids(repo: str, password: str, ids: list[str]) -> ResticResult:
    """Forget the snapshots named by *ids* and prune what only they held: a
    retention Kazma decided itself (``encrypted_cloud.snapshots_to_forget``,
    which a restic policy cannot say). An empty list does nothing."""
    if not ids:
        return ResticResult(ok=True, action="forget", repo=repo, skipped="nothing to forget")
    return _run(["forget", "--prune", *ids], repo, password, action="forget")


def check(
    repo: str,
    password: str,
    *,
    read_data: bool = False,
    read_data_subset: str = "",
) -> ResticResult:
    """Verify the repository. Metadata only unless asked for more.

    ``read_data_subset`` ("5%", "1/10", …) re-reads and re-hashes a SLICE of
    the packs. Bit rot is the failure a structural check cannot see, and
    reading everything on a repo this size is too slow to run on a schedule —
    a subset each week eventually covers the whole repo and costs minutes.
    """
    args = ["check"]
    if read_data:
        # Reads and verifies every pack rather than just the metadata. Slow,
        # and the only thing that catches bit rot in the stored data.
        args.append("--read-data")
    elif read_data_subset:
        args.append(f"--read-data-subset={read_data_subset}")
    return _run(args, repo, password, action="check", timeout=3600)


def repo_state(repo: str, password: str) -> tuple[str, str]:
    """``("ready", "")`` when *repo* opens with *password*, ``("missing", "")``
    when there is no repository there yet, ``("wrong_passphrase", "")`` when
    one is there and the passphrase opens none of its keys, else
    ``("error", restic's answer)``. One ``restic cat config``."""
    res = _run(["cat", "config"], repo, password, action="probe", timeout=120)
    if res.ok and not res.skipped:
        return "ready", ""
    if _no_repository(res):
        return "missing", ""
    if _wrong_password(res):
        return "wrong_passphrase", ""
    return "error", res.error or res.skipped or "restic did not answer"


def _snapshot_when(snap: dict[str, Any]) -> Any:
    """A snapshot's time as a moment (restic writes nanoseconds and an
    offset), or None when it cannot be read."""
    import datetime

    try:
        return datetime.datetime.fromisoformat(str(snap.get("time") or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def snapshots_listed(repo: str, password: str, *, tag: str = "") -> list[dict[str, Any]] | None:
    """The snapshots in *repo* (with *tag*, when given), restic's own fields,
    or None when the listing failed: an empty list is a repository that
    answered and holds none, never a listing that did not work (the restore
    drill tells "not there yet" from "could not be read" by it)."""
    import json as _json

    args = ["snapshots", "--json"] + (["--tag", tag] if tag else [])
    res = _run(args, repo, password, action="snapshots", timeout=300)
    if not res.ok or res.skipped:
        return None
    try:
        snaps = _json.loads(res.stdout or "[]")
    except ValueError:
        return None
    return [s for s in snaps if isinstance(s, dict)] if isinstance(snaps, list) else None


def newest_of(snapshots: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest of *snapshots* by restic's time (the later listed on a
    tie), or None when none has a time that can be read."""
    dated = [(when, i, s) for i, s in enumerate(snapshots)
             if isinstance(s, dict) and (when := _snapshot_when(s)) is not None]
    return max(dated, key=lambda item: (item[0], item[1]))[2] if dated else None


def newest_snapshot_time(repo: str, password: str, *, tag: str = "") -> str:
    """The newest snapshot's time in *repo* (with *tag*, when given), as
    restic writes it (RFC 3339), or "" when there is none or the listing
    failed."""
    newest = newest_of(snapshots_listed(repo, password, tag=tag) or [])
    return str(newest.get("time") or "") if newest else ""


def list_files(repo: str, password: str, snapshot: str) -> list[dict[str, Any]] | None:
    """Every file of *snapshot* (``restic ls --json``: ``name``, ``path`` as
    restic writes it, ``size``), or None when it could not be listed. Reads
    the snapshot's tree only, never its data."""
    import json as _json

    res = _run(["ls", "--json", snapshot], repo, password, action="ls", timeout=900)
    if not res.ok or res.skipped:
        return None
    files: list[dict[str, Any]] = []
    for line in res.stdout.splitlines():
        try:
            node = _json.loads(line)
        except ValueError:
            continue
        if isinstance(node, dict) and node.get("type") == "file" and node.get("path"):
            files.append(node)
    return files


def dump_file(repo: str, password: str, snapshot: str, path: str, target: Path) -> ResticResult:
    """Write one file of *snapshot* (*path* as :func:`list_files` names it)
    to *target* (``restic dump``): a file read back alone, with none of the
    folders a ``restore`` rebuilds around it. *target* is removed when the
    dump fails."""
    res = _run(["dump", snapshot, path], repo, password, action="dump", stdout_to=target)
    if not res.ok:
        target.unlink(missing_ok=True)
    return res


def snapshots(repo: str, password: str) -> ResticResult:
    res = _run(["snapshots", "--json"], repo, password, action="snapshots", timeout=300)
    if res.ok:
        import json as _json

        try:
            snaps = _json.loads(res.stdout or "[]")
            res.detail["count"] = len(snaps)
            res.detail["latest"] = (snaps[-1].get("time") if snaps else "")
        except Exception:  # noqa: BLE001
            res.detail["count"] = 0
    return res


def rotate_password(
    repos: dict[str, str],
    old: str,
    new: str,
    *,
    persist: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Replace the repository passphrase without re-encrypting the data.

    restic keys are indirection: the data is encrypted with a master key,
    and each passphrase merely unlocks a copy of it. Adding a key and
    removing the old one therefore costs nothing and rewrites nothing.

    Order matters and is the whole safety of this function. The new key is
    added to EVERY repository and verified to actually work before ANY old
    key is removed. Removing first, or removing from one repository while
    another still rejects the new key, would leave a repository nobody can
    open -- turning a precautionary rotation into the data loss it was
    meant to prevent.

    ``persist`` closes the last window in that ordering, and it exists
    because the first live rotation walked straight into it. The caller
    used to store the new passphrase only after this function returned,
    which leaves an interval -- old keys revoked, new passphrase still
    only in memory -- where killing the process locks every repository
    forever. That interval was observed: mid-rotation the local repository
    genuinely stopped opening with the stored passphrase.

    So the new passphrase is written HERE, after every repository has
    verified it and before the first old key is revoked. Worst case the
    file names a passphrase that both keys accept, which is harmless; the
    alternative worst case is a repository nobody can ever open.
    """
    out: dict[str, Any] = {"added": [], "verified": [], "removed": [], "errors": []}
    targets = {k: v for k, v in repos.items() if v}

    # restic reads the new passphrase from a FILE, not stdin ("--new-password-file -"
    # is taken literally and fails with "- does not exist"). The file is written
    # with a restrictive mode, lives only for the duration of the call, and is
    # removed in a finally so a crash mid-rotation cannot leave a passphrase
    # lying in the temp directory.
    import tempfile

    fd, pw_path = tempfile.mkstemp(prefix="kazma-restic-", suffix=".pw")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(new)
        try:
            os.chmod(pw_path, 0o600)
        except OSError:
            pass

        for name, repo in targets.items():
            res = _run(["key", "add", "--new-password-file", pw_path], repo, old,
                       action="key-add", timeout=600)
            if res.ok:
                out["added"].append(name)
            else:
                out["errors"].append(f"{name}: add failed: {res.error[:200]}")
    finally:
        try:
            os.remove(pw_path)
        except OSError:
            pass

    if out["errors"]:
        out["ok"] = False
        out["note"] = "no old key removed; every repository still opens with it"
        return out

    for name, repo in targets.items():
        if _run(["cat", "config"], repo, new, action="verify", timeout=300).ok:
            out["verified"].append(name)
        else:
            out["errors"].append(f"{name}: the new passphrase does not open it")

    if len(out["verified"]) != len(targets):
        out["ok"] = False
        out["note"] = "no old key removed; the old passphrase still works"
        return out

    # Persist BEFORE revoking anything -- see the note in the docstring.
    if persist is not None:
        try:
            persist(new)
            out["persisted"] = True
        except Exception as exc:  # noqa: BLE001
            out["ok"] = False
            out["errors"].append(f"could not store the new passphrase: {exc}")
            out["note"] = (
                "no old key removed; refusing to revoke a working passphrase "
                "when the replacement could not be saved"
            )
            return out

    for name, repo in targets.items():
        listed = _run(["key", "list", "--json"], repo, new,
                      action="key-list", timeout=300)
        old_ids: list[str] = []
        try:
            import json as _json

            for k in _json.loads(listed.stdout or "[]"):
                if not k.get("current"):
                    old_ids.append(str(k.get("id") or ""))
        except Exception:  # noqa: BLE001
            out["errors"].append(f"{name}: could not list keys")
            continue
        for kid in old_ids:
            if _run(["key", "remove", kid], repo, new,
                    action="key-remove", timeout=300).ok:
                out["removed"].append(f"{name}:{kid[:8]}")

    out["ok"] = not out["errors"]
    return out


def restore(repo: str, password: str, target: str, *,
            snapshot: str = "latest") -> ResticResult:
    """Restore a snapshot into *target*. Refuses a non-empty directory.

    The target is created fresh on purpose. Restoring over an existing tree
    interleaves old and new state, and the result looks plausible while
    being neither.
    """
    t = Path(target)
    if t.exists() and any(t.iterdir()):
        r = ResticResult(action="restore", repo=repo)
        r.error = (
            f"restore target {target} is not empty. Restoring over existing "
            "files mixes two states into one that looks plausible and is "
            "neither. Point at a fresh directory."
        )
        return r
    t.mkdir(parents=True, exist_ok=True)
    res = _run(["restore", snapshot, "--target", str(t)], repo, password,
               action="restore")
    if not res.ok:
        benign, count = _only_directory_timestamp_errors(res.error + res.stdout)
        if benign:
            # Windows only, and cosmetic. restic reconstructs the source's
            # absolute path under the target, which means synthesising
            # directories like <target>\C\Users -- and it cannot set a
            # timestamp on those, so it exits non-zero after restoring every
            # byte correctly. Verified: "Restored 13 / 14 files/dirs", all
            # data present, the one failure being a directory mtime.
            #
            # Narrow on purpose. Only timestamp failures are forgiven, and
            # only when they are the ONLY errors reported -- a blanket
            # ignore here would turn a genuinely failed restore into a
            # reported success, which is the worst bug this file could have.
            res.ok = True
            res.detail["timestamp_warnings"] = count
            logger.warning(
                "[restic] restore completed; %d directory timestamp(s) could "
                "not be set (Windows path reconstruction, data unaffected)",
                count,
            )
    if os.name == "nt" and not res.skipped and any(t.iterdir()):
        _release_rebuilt_parents(t, repo, password, snapshot, res)
    return res


def _release_rebuilt_parents(target: Path, repo: str, password: str,
                             snapshot: str, res: ResticResult) -> None:
    """Give the folders restic rebuilt above a backup the target's rights.

    restic restores a snapshot under the source's absolute path, so
    ``C:\\Users\\me\\data`` comes back as ``<target>\\C\\Users\\me\\data``,
    and every rebuilt parent takes the rights recorded for the REAL folder.
    ``C:\\Users`` lets an ordinary account read but not delete, and carries
    the read-only flag, so a restore made by that account could not be
    removed by it. pytest could not clean up after the restic tests and kept
    each run's whole temp folder (29 of them, 7.5 GB, on 2026-11-13).

    Only the rebuilt parents change: their recorded rights describe folders
    outside the backup. Each one, top down, takes the rights it inherits
    from the target (``icacls /reset``, never ``/T``) and loses the
    read-only flag. The backed-up folder and everything in it keep what the
    snapshot recorded.
    """
    import json as _json

    listed = _run(["snapshots", snapshot, "--json"], repo, password,
                  action="snapshots", timeout=300)
    paths: list[str] = []
    if listed.ok:
        try:
            for snap in _json.loads(listed.stdout or "[]"):
                if isinstance(snap, dict):
                    paths += [str(p) for p in snap.get("paths") or []]
        except ValueError:
            paths = []
    if not paths:
        logger.warning(
            "[restic] could not read which paths snapshot %s holds; the "
            "folders rebuilt above them in %s keep their original rights "
            "and may need an administrator to remove", snapshot, target)
        return
    parents = _rebuilt_parents(target, paths)
    kept = [d for d in parents if not _take_target_rights(d)]
    res.detail["parents_released"] = len(parents) - len(kept)
    if kept:
        res.detail["parents_kept"] = [str(d) for d in kept]
        logger.warning(
            "[restic] %d folder(s) rebuilt above the restored backup keep "
            "their original rights and may need an administrator to remove: "
            "%s", len(kept), kept[0])


def _rebuilt_parents(target: Path, paths: list[str]) -> list[Path]:
    """The folders restic rebuilt under *target* above each snapshot path, top down.

    ``C:\\a\\b\\data`` is restored as ``<target>\\C\\a\\b\\data``: the rebuilt
    parents are ``C``, ``C\\a`` and ``C\\a\\b``. A path that is not on a
    drive letter, or a drive root, has none.
    """
    from pathlib import PureWindowsPath

    depth_of: dict[Path, int] = {}
    for raw in paths:
        p = PureWindowsPath(raw)
        if len(p.drive) != 2 or p.drive[1] != ":" or len(p.parts) < 2:
            continue
        here = target / p.drive[0]
        depth_of[here] = 0
        for depth, part in enumerate(p.parts[1:-1], start=1):
            here = here / part
            depth_of[here] = depth
    ordered = sorted(depth_of, key=lambda d: (depth_of[d], str(d)))
    return [d for d in ordered if d.is_dir()]


def _take_target_rights(folder: Path) -> bool:
    """Reset *folder* to the rights it inherits and clear its read-only flag.

    The account that ran the restore owns what restic rebuilt (restic cannot
    give an ordinary account's folder to another owner), and an owner may
    always rewrite a folder's rights: no administrator is needed.
    """
    import stat

    try:
        done = subprocess.run(
            ["icacls", str(folder), "/reset", "/Q"], capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60,
            check=False, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if done.returncode != 0:
        return False
    try:
        os.chmod(folder, stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        return False
    return True


def _only_directory_timestamp_errors(text: str) -> tuple[bool, int]:
    """True when every reported error is a directory-timestamp failure."""
    import re

    if not text:
        return False, 0
    m = re.search(r"There were (\d+) errors", text)
    if not m:
        return False, 0
    total = int(m.group(1))
    ts = len(re.findall(r"failed to restore timestamp", text))
    return (ts > 0 and ts == total), ts
