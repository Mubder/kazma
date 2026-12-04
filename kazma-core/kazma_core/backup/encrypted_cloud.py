"""An encrypted copy of every backup in the owner's own S3 bucket (Cloudflare
R2, Backblaze B2, Amazon S3, MinIO): Settings -> Backup -> "Encrypted cloud
copy" (2026-12-05).

The only cloud copy was the provider's zip (Settings -> Backup -> Offsite
Backup), and it is not encrypted: anyone who can read the bucket reads the
chats, memory and settings, and the Postgres WAL archive sent every segment
and weekly base backup there too, plain, whatever the zip's switch said.
Spaces cannot be switched on while a plain copy leaves the machine (decision
N10), and the owner had no encrypted way to keep his only copy off it.

This is that way, beside the zip in the same bucket:

* a restic repository at ``s3:<endpoint>/<bucket>/kazma-restic``
  (:func:`destination`, ``restic_repo.repo_paths()["cloud"]``), in the bucket
  of the S3 / Backblaze B2 card -- its key, secret, endpoint and region
  (``cloud_sync.s3_settings``): nothing new to type;
* encrypted with Kazma's restic passphrase, the one the local repository and
  the folder copy use;
* every universal backup and every Postgres dump is copied there (the
  repositories a backup goes to, ``restic_repo.configured_repos``), and the
  WAL archive with its weekly base backups (``wal_archive._push_offsite``),
  instead of the provider's unencrypted segments: switched on, the WAL
  archive's plain copy stops (:func:`covers_wal`, the one rule
  ``universal.plain_copy_configured`` asks too);
* the newest ``backups.offsite.keep`` copies of each kind are kept (the cloud
  keep count; 0 keeps every copy: :func:`keep_policy`), applied by the
  nightly restic maintenance after a good copy;
* the repository is made by the first copy (``restic_repo.backup``);
* the bucket's secret key is read from the vault for each restic run and
  handed to that run alone, in an environment built by ``tool_child_env()``
  (:func:`restic_env`): never on a command line, never in the server's
  environment, never a child of anything else;
* the restore drill restores the newest generation from it into a scratch
  folder and checks it (``restore_drill.run_cloud_drill``): every week, and
  on the page's "Prove a restore".

Restore when the machine is gone: the bucket's key and secret and the backup
passphrase, kept off this machine, and
``python -m kazma_core.backup.restore --repo s3:<endpoint>/<bucket>/kazma-restic
--target <empty folder>`` with ``AWS_ACCESS_KEY_ID`` / ``AWS_SECRET_ACCESS_KEY``
set in that shell (``AWS_DEFAULT_REGION=auto`` for R2).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = [
    "DRILL_KEY",
    "ENABLED_KEY",
    "LAST_COPY_KEY",
    "PROBLEMS",
    "REPO_FOLDER",
    "WAL_COPY_KEY",
    "CloudCredentialsMissing",
    "Destination",
    "covers_wal",
    "destination",
    "keep_policy",
    "last_record",
    "page_state",
    "record_copy",
    "repo_for_backup",
    "restic_env",
    "switch_on_problem",
    "switched_on",
    "test",
]

#: The switch (Settings -> Backup -> Encrypted cloud copy).
ENABLED_KEY = "backups.encrypted_cloud.enabled"
#: Kazma's repository inside the bucket, beside the zips' ``kazma-backups``.
REPO_FOLDER = "kazma-restic"
#: Runtime: the last copy of a universal backup ({at, ok, snapshot_id, error,
#: last_ok_at}); the page's "Last copy".
LAST_COPY_KEY = "system.backups.encrypted_cloud.last_copy"
#: Runtime: the last copy of the WAL archive, and what it held
#: ({at, ok, segment, bases, error, last_ok_at}).
WAL_COPY_KEY = "system.backups.encrypted_cloud.wal_copy"
#: Runtime: the last restore drill of the cloud copy ({at, verdict, summary,
#: running}).
DRILL_KEY = "backup.restore_drill.cloud"

#: Why the S3 card's settings make no destination: the page words each.
PROBLEMS = ("no_key", "no_bucket", "bad_bucket", "bad_endpoint")

# A bucket name is one path segment: S3's own rule is narrower (lower case,
# 3-63); MinIO and older buckets are looser. Never a slash, a space or a dot
# alone, which would move the repository out of the bucket's root.
_BUCKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,254}$")


class CloudCredentialsMissing(RuntimeError):
    """The encrypted cloud copy's repository was asked for, and its key or
    secret is not there: restic is never started without them (it would
    take whatever the server's environment holds)."""


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def switched_on() -> bool:
    """Is the encrypted cloud copy switched on? Raises what the store raises:
    the WAL archive's push and ``plain_copy_configured`` must never read an
    unreadable store as "off" (off sends the WAL archive plain)."""
    return _store().get(ENABLED_KEY) is True


def covers_wal() -> bool:
    """The one rule for the WAL archive's copy: switched on, it goes
    encrypted (or stays here while it cannot), never plain. Asked by
    ``wal_archive._push_offsite`` and ``universal.plain_copy_configured``.
    Raises what the store raises."""
    return switched_on()


@dataclass(frozen=True)
class Destination:
    """Where the repository is: from the S3 / Backblaze B2 card's settings."""

    endpoint: str       #: scheme and host, no trailing slash
    bucket: str
    region: str
    access_key: str

    @property
    def repo(self) -> str:
        """restic's address of the repository (no credential in it)."""
        return f"s3:{self.endpoint}/{self.bucket}/{REPO_FOLDER}"

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).netloc

    @property
    def where(self) -> str:
        """What the page shows: the bucket and the folder in it."""
        return f"{self.bucket}/{REPO_FOLDER}"


def _endpoint(raw: str, region: str) -> str | None:
    """*raw* as ``scheme://host[:port]``; AWS's own for an empty one. None
    when it names a path, a user or is not a host (``bad_endpoint``)."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return f"https://s3.{region}.amazonaws.com"
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def destination() -> tuple[Destination | None, str]:
    """``(destination, "")``, or ``(None, problem)`` with a code of
    :data:`PROBLEMS`. Reads settings, not the secret (blocking)."""
    from kazma_core.backup.cloud_sync import s3_settings

    s3 = s3_settings(with_secret=False)
    region = (s3.get("region") or "").strip() or "us-east-1"
    if not (s3.get("access_key") or "").strip():
        return None, "no_key"
    bucket = (s3.get("bucket") or "").strip()
    if not bucket:
        return None, "no_bucket"
    if not _BUCKET.match(bucket) or bucket.strip(".") == "":
        return None, "bad_bucket"
    endpoint = _endpoint(s3.get("endpoint") or "", region)
    if endpoint is None:
        return None, "bad_endpoint"
    return Destination(endpoint, bucket, region, s3["access_key"].strip()), ""


def repo_for_backup() -> str:
    """The repository a backup is copied into, or "" (off, the store cannot
    answer, or no destination: ``universal._snapshot_to_restic`` says so for
    a switch that is on). Never raises."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        if not switched_on():
            return ""
    except store_errors():
        logger.warning("[encrypted-cloud] the switch could not be read: no encrypted cloud copy this time")
        return ""
    dest, _problem = destination()
    return dest.repo if dest else ""


def restic_env(repo: str) -> dict[str, str] | None:
    """The credentials restic needs for *repo*, or None when *repo* is not the
    encrypted cloud copy's repository (any other repository runs as before).

    ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY`` (from the vault, now) and
    ``AWS_DEFAULT_REGION``: ``restic_repo.child_env`` adds them to
    ``tool_child_env()`` for that one run. Matched by the repository's
    address built from the card's settings, whether the switch is on or not,
    so a restore or a drill of the copy works after it is switched off.
    Raises :class:`CloudCredentialsMissing` without the key or the secret:
    restic must never fall back to whatever the server's environment holds."""
    if not repo.startswith("s3:"):
        return None
    dest, _problem = destination()
    if dest is None or repo != dest.repo:
        return None
    from kazma_core.backup.cloud_sync import s3_settings

    secret = s3_settings().get("secret_key") or ""
    if not secret:
        raise CloudCredentialsMissing(
            "the S3 / Backblaze B2 card's secret key is not saved, or the vault could not be read")
    return {
        "AWS_ACCESS_KEY_ID": dest.access_key,
        "AWS_SECRET_ACCESS_KEY": secret,
        "AWS_DEFAULT_REGION": dest.region,
    }


def keep_policy() -> tuple[str, ...] | None:
    """restic ``forget``'s policy for the cloud repository: the newest
    ``backups.offsite.keep`` snapshots of each kind (universal, pg, pgwal);
    None keeps every copy (keep 0). A store that cannot answer keeps the
    default count, never "keep none"."""
    from kazma_core.backup.universal import OFFSITE_KEEP_KEY, offsite_keep
    from kazma_core.db.pg_helpers import store_errors

    try:
        keep = offsite_keep(_store().get(OFFSITE_KEEP_KEY))
    except store_errors():
        keep = offsite_keep(None)
    return None if keep <= 0 else ("--keep-last", str(keep))


def record_copy(key: str, ok: bool, *, error: str = "", interrupted: bool = False,
                **detail: Any) -> None:
    """Keep the last copy's outcome under *key* (:data:`LAST_COPY_KEY` or
    :data:`WAL_COPY_KEY`) for the page; a good one also as ``last_ok_at``.
    A store that cannot keep it is a WARNING, never a failed copy."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.errors import redact_secrets

    now = time.time()
    try:
        store = _store()
        before = store.get(key)
        last_ok = before.get("last_ok_at") if isinstance(before, dict) else None
        value: dict[str, Any] = {"at": now, "ok": bool(ok), **detail}
        if error:
            value["error"] = redact_secrets(error)[:300]
        if interrupted:
            value["interrupted"] = True
        value["last_ok_at"] = now if ok else last_ok
        store.set(key, value, category="system")
    except store_errors():
        logger.warning("[encrypted-cloud] the last copy's outcome could not be kept", exc_info=True)


def last_record(key: str) -> dict[str, Any] | None:
    from kazma_core.db.pg_helpers import store_errors

    try:
        value = _store().get(key)
    except store_errors():
        return None
    return value if isinstance(value, dict) else None


def switch_on_problem() -> str:
    """Why the copy cannot be switched on now, as a code the page words, or
    "": a destination problem (:data:`PROBLEMS`), ``no_secret`` (the card's
    secret key is not in the vault), ``no_restic`` or ``no_passphrase``. A
    switch that is on with nowhere to go copies nothing and stops the WAL
    archive's plain copy: refused before it is stored."""
    from kazma_core.backup.restic_repo import ensure_password, restic_available

    dest, problem = destination()
    if dest is None:
        return problem
    try:
        restic_env(dest.repo)
    except CloudCredentialsMissing:
        return "no_secret"
    if not restic_available():
        return "no_restic"
    if not ensure_password()[0]:
        return "no_passphrase"
    return ""


def _wal_goes(on: bool, provider: str) -> str:
    """Where the WAL archive's copy goes: ``none`` (no WAL archive here),
    ``encrypted``, ``plain`` (the provider, unencrypted) or ``local``."""
    from kazma_core.backup.wal_archive import archive_set_up

    if not archive_set_up():
        return "none"
    if on:
        return "encrypted"
    return "plain" if provider else "local"


def page_state() -> dict[str, Any]:
    """What Settings -> Backup -> Encrypted cloud copy shows. Never raises: a
    part that cannot be read is said (``unreadable``).

    ``state``: ``off``; ``no_destination`` (on, with ``problem``); ``new``
    (on, no copy yet: the next backup makes the repository); ``ready`` (the
    last copy succeeded); ``failing`` (the last copy failed).
    ``wal.goes``: where the WAL archive's copy goes now. ``plain``: what still
    leaves the machine unencrypted (``zip``, ``wal``), and the one answer
    ``any`` (``universal.plain_copy_configured``)."""
    from kazma_core.backup.restic_repo import ensure_password, password_is_offsite_ack, restic_available
    from kazma_core.backup.universal import _universal_copy_settings, plain_copy_configured
    from kazma_core.db.pg_helpers import store_errors

    out: dict[str, Any] = {
        "enabled": False, "state": "off", "problem": "", "bucket": "", "host": "", "where": "",
        "keep": 7, "last_copy": None, "unreadable": False,
        "restic": restic_available(), "passphrase": bool(ensure_password()[0]),
        "passphrase_offsite": password_is_offsite_ack(),
    }
    try:
        on = switched_on()
        store = _store()
        provider, _remote, zip_leaves = _universal_copy_settings(store)
        any_plain = plain_copy_configured()
    except store_errors():
        logger.warning("[encrypted-cloud] the backup settings could not be read for the page", exc_info=True)
        return {**out, "unreadable": True}
    policy = keep_policy()
    dest, problem = destination()
    out.update(enabled=on, keep=int(policy[1]) if policy else 0)
    if dest is not None:
        out.update(bucket=dest.bucket, host=dest.host, where=dest.where)
    last = last_record(LAST_COPY_KEY)
    out["last_copy"] = last
    if on:
        if dest is None:
            out.update(state="no_destination", problem=problem)
        elif last is None:
            out["state"] = "new"
        else:
            out["state"] = "ready" if last.get("ok") else "failing"
    out["wal"] = {"goes": _wal_goes(on, provider), "last_copy": last_record(WAL_COPY_KEY)}
    out["plain"] = {"zip": zip_leaves, "wal": bool(provider) and not on, "any": any_plain}
    out["drill"] = last_record(DRILL_KEY)
    return out


def _check(name: str, ok: bool, detail: str = "") -> dict[str, Any]:
    return {"check": name, "ok": bool(ok), "detail": detail}


def test() -> dict[str, Any]:
    """Check the encrypted cloud copy without changing anything but a probe:
    restic and the passphrase are there, the S3 card names a bucket with its
    key and secret, Kazma can write (and remove) a file under the
    repository's ``locks/`` (the probe every restic run makes first), the
    repository opens with Kazma's passphrase or the next backup makes it, and
    when it holds a copy, the newest one's time.

    ``{ok, problem?, repo, checks: [{check, ok, detail}]}``. Blocking (network
    calls): a plain ``def`` route, off the event loop."""
    from kazma_core.backup import restic_repo
    from kazma_core.errors import redact_secrets

    checks: list[dict[str, Any]] = []
    restic = restic_repo.restic_available()
    checks.append(_check("restic", restic))
    password = restic_repo.ensure_password()[0] if restic else ""
    checks.append(_check("passphrase", bool(password)))
    checks.append(_check("passphrase_offsite", restic_repo.password_is_offsite_ack()))
    dest, problem = destination()
    checks.append(_check("bucket", dest is not None, problem or (dest.where if dest else "")))
    if dest is None:
        return {"ok": False, "problem": problem, "repo": "", "checks": checks}
    try:
        restic_env(dest.repo)
        checks.append(_check("secret", True))
    except CloudCredentialsMissing:
        checks.append(_check("secret", False))
        return {"ok": False, "repo": dest.where, "checks": checks}
    writable, why = restic_repo.remote_writable(dest.repo, force=True)
    checks.append(_check("writable", writable, "" if writable else redact_secrets(why)[:300]))
    if writable and restic and password:
        state, error = restic_repo.repo_state(dest.repo, password)
        checks.append(_check("repository", state in ("ready", "missing"),
                             state if state != "error" else redact_secrets(error)[:300]))
        if state == "ready":
            latest = restic_repo.newest_snapshot_time(dest.repo, password, tag="universal")
            checks.append(_check("last_copy", bool(latest), latest or ""))
    blocking = {"restic", "passphrase", "bucket", "secret", "writable", "repository"}
    ok = all(c["ok"] for c in checks if c["check"] in blocking) and any(
        c["check"] == "repository" for c in checks)
    return {"ok": ok, "repo": dest.where, "checks": checks}
